"""Harness de evaluacion de Fase 0 (PRD v0.3 seccion 16 y AC-15 / AC-16).

Ejecuta el set de pasajes de prueba contra un modelo local configurado en llama-server,
registra tiempos por etapa, reintentos, validacion determinista y genera un informe
en JSON y Markdown listo para puntuar con la rubrica de 7 criterios.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from director_virtual.llm_provider import LLMProvider
from director_virtual.pipeline import PipelineConfig, run_staged_pipeline

RUBRIC_CRITERIA = [
    ("Fidelidad", "Respeta los hechos del texto y marca lo inventado?"),
    ("Cobertura", "Evita tanto una toma por frase como una sola toma para todo el beat?"),
    ("Motivacion de camara", "Cada movimiento y cada inserto tiene una razon narrativa?"),
    ("Variedad de planos", "Las escalas y composiciones varian con intencion?"),
    ("Continuidad", "Se respetan eje, posiciones, utileria y luz entre tomas?"),
    ("Realizabilidad", "Cada toma es generable como clip independiente dentro del limite de duracion?"),
    ("Calidad del prompt", "Es autonomo, concreto y sin adjetivos acumulados?"),
]


def load_passages(passages_path: Path, only_ids: list[str] | None = None) -> list[dict]:
    data = json.loads(passages_path.read_text(encoding="utf-8"))
    passages = data["passages"]
    if only_ids:
        wanted = {pid.upper() for pid in only_ids}
        passages = [p for p in passages if p["id"].upper() in wanted]
    return passages


def run_evaluation(
    *,
    passages_path: Path,
    provider: LLMProvider,
    model_label: str,
    output_dir: Path,
    config: PipelineConfig | None = None,
    only_ids: list[str] | None = None,
) -> Path:
    """Ejecuta el set de pasajes y guarda reporte JSON + Markdown en output_dir."""
    cfg = config or PipelineConfig()
    passages = load_passages(passages_path, only_ids=only_ids)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_dir = output_dir / f"{model_label}_{timestamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    summary_rows: list[dict] = []
    md_lines: list[str] = [
        f"# Informe de Evaluacion — `{model_label}`",
        "",
        f"- **Fecha (UTC):** {timestamp}",
        f"- **Temperatura:** {cfg.temperature} | **Seed:** {cfg.seed}",
        f"- **Limite de clip:** {cfg.clip_duration_limit}s | **Idioma prompt:** {cfg.prompt_language}",
        f"- **Pasajes evaluados:** {len(passages)}",
        "",
        "## Resumen tecnico",
        "",
        "| Pasaje | Categoria | Tomas | Tiempo (s) | Reintentos | Errores val. | Avisos val. | Estado |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]

    details_md: list[str] = ["", "## Detalle por pasaje (para puntuacion por rubrica)", ""]

    for p in passages:
        pid = p["id"]
        p_work = run_dir / pid
        t0 = time.perf_counter()
        try:
            res = run_staged_pipeline(
                source_text=p["text"],
                provider=provider,
                config=cfg,
                work_dir=p_work,
            )
            elapsed = round(time.perf_counter() - t0, 2)
            total_shots = sum(len(b.shots) for b in res.beats)
            total_retries = sum(m.retries for m in res.metrics)
            total_errors = sum(len(v.errors) for v in res.validations.values())
            total_warnings = sum(len(v.warnings) for v in res.validations.values())
            status = "OK" if total_errors == 0 else "CON_ERRORES"

            # Guardar salida consolidada del pasaje
            (p_work / "result.json").write_text(
                json.dumps(
                    {
                        "passage": p,
                        "elapsed_seconds": elapsed,
                        "bibles": [b.model_dump() for b in res.bibles],
                        "beats": [b.model_dump() for b in res.beats],
                        "metrics": [m.__dict__ for m in res.metrics],
                        "validation": {
                            bid: {
                                "is_valid": rep.is_valid,
                                "errors": [e.__dict__ for e in rep.errors],
                                "warnings": [w.__dict__ for w in rep.warnings],
                            }
                            for bid, rep in res.validations.items()
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            summary_rows.append(
                {
                    "id": pid,
                    "category": p["category"],
                    "shots": total_shots,
                    "elapsed_seconds": elapsed,
                    "retries": total_retries,
                    "errors": total_errors,
                    "warnings": total_warnings,
                    "status": status,
                }
            )
            md_lines.append(
                f"| {pid} | {p['category']} | {total_shots} | {elapsed} | {total_retries} | {total_errors} | {total_warnings} | {status} |"
            )

            details_md.append(f"### {pid} — {p['category']}")
            details_md.append(f"> {p['text']}")
            details_md.append("")
            for beat in res.beats:
                details_md.append(f"**Beat `{beat.beat_id}`** — *Intencion:* {beat.dramatic_intent}")
                for sh in beat.shots:
                    details_md.append(
                        f"- **{sh.shot_id}** (`{sh.shot_size.value}`, `{sh.camera_angle.value}`, "
                        f"cam: `{sh.camera_movement.type.value}`, {sh.clip_duration_target_seconds}s): "
                        f"{sh.visual_description}"
                    )
                    details_md.append(f"  - *Proposito:* {sh.dramatic_purpose}")
                    details_md.append(f"  - *Sujeto:* {sh.subject_movement} | *Camara motivacion:* {sh.camera_movement.motivation}")
                    details_md.append(f"  - *Prompt ({sh.video_prompt.language}):* `{sh.video_prompt.text}`")
                details_md.append("")

            details_md.append("**Puntuacion rubrica (1-5):**")
            for crit, q in RUBRIC_CRITERIA:
                details_md.append(f"- [ ] {crit} ({q}): ___ / 5")
            details_md.append("")

        except Exception as exc:
            elapsed = round(time.perf_counter() - t0, 2)
            summary_rows.append(
                {
                    "id": pid,
                    "category": p["category"],
                    "shots": 0,
                    "elapsed_seconds": elapsed,
                    "retries": 0,
                    "errors": 1,
                    "warnings": 0,
                    "status": f"ERROR: {exc}",
                }
            )
            md_lines.append(
                f"| {pid} | {p['category']} | 0 | {elapsed} | 0 | 1 | 0 | ERROR |"
            )
            details_md.append(f"### {pid} — ERROR\n```\n{exc}\n```\n")

    report_json = run_dir / "summary.json"
    report_json.write_text(
        json.dumps(
            {
                "model_label": model_label,
                "timestamp_utc": timestamp,
                "config": cfg.__dict__,
                "rows": summary_rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    report_md = run_dir / "report.md"
    report_md.write_text("\n".join(md_lines + details_md), encoding="utf-8")
    return report_md
