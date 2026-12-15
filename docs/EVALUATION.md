# Evaluacion de Calidad — Fase 0

Documento vivo de evaluacion de modelos locales (PRD v0.3 seccion 16 y criterios AC-15 / AC-16).

## 1. Set de pasajes de prueba

El set de 8 pasajes reside en [`eval/passages.json`](../eval/passages.json):

| ID | Tipo de pasaje | Que pone a prueba |
|---|---|---|
| P01 | Espacio contemplativo (caso del astronauta) | Establecimiento, revelacion gradual, tono emocional |
| P02 | Dialogo entre dos personajes | Eje de accion, contraplanos, direccion de mirada |
| P03 | Accion fisica rapida | Fragmentacion en clips cortos, claridad espacial |
| P04 | Salto temporal o flashback | Marcado de cambio de tiempo, continuidad de biblia |
| P05 | Monologo interior sin accion visible | Traduccion a imagenes sin inventar hechos |
| P06 | Varios lugares en un solo parrafo | Segmentacion y transiciones |
| P07 | Pasaje ambiguo con datos faltantes | Explicitar supuestos sin bloquear |
| P08 | Objeto clave que debe rastrearse | Continuidad de utileria |

## 2. Rubrica (1 a 5 por criterio)

1. **Fidelidad:** Respeta los hechos del texto y marca lo inventado?
2. **Cobertura:** Evita tanto una toma por frase como una sola toma para todo el beat?
3. **Motivacion de camara:** Cada movimiento y cada inserto tiene una razon narrativa?
4. **Variedad de planos:** Las escalas y composiciones varian con intencion?
5. **Continuidad:** Se respetan eje, posiciones, utileria y luz entre tomas?
6. **Realizabilidad:** Cada toma es generable como clip independiente dentro del limite de duracion?
7. **Calidad del prompt:** Es autonomo, concreto y sin adjetivos acumulados?

**Umbral objetivo inicial:** Promedio general >= **3.5 / 5**, sin puntuaciones de **1 ni 2** en **Fidelidad** o **Continuidad** en al menos el **80%** de los pasajes.

## 3. Candidatos seleccionados de `E:\llama.cpp\launch\profiles.json`

| Perfil ID | Modelo | Tamano / Estrategia RTX 5070 12 GB | Velocidad ref. (profiles.json) |
|---|---|---|---|
| `q38-9b` | Qwen3.8-9B Distill Q4_K_M | 5.8 GB (100% VRAM) | 91.6 tok/s |
| `q35-9b` | Qwen3.5-9B Q6_K_L (MTP) | 8.5 GB (100% VRAM) | 64.2 tok/s |
| `gemma4-26b` | Gemma-4-26B-A4B QAT Q4_0 (MoE) | 14.4 GB (`--n-cpu-moe 99`) | 33.4 tok/s |

*(Tambien disponibles como respaldo: `saluki-27b` a 49.8 tok/s, `gemma4-19b` a 34.8 tok/s, `devstral-24b` a 15.1 tok/s).*

## 4. Resultados medidos

> **Estado:** Comparativa inicial en vivo (pasaje **P01**) completada para **3 modelos locales** (`gemma3-4b`, `q38-9b` y `gemma4-26b` con `--reasoning off`). `gemma4-26b --reasoning off` es el ganador claro en calidad de direccion y prompts en ingles.

| Modelo | Alcance probado | VRAM usada | Tomas (P01) | Tiempo (s) | Reintentos JSON | Errores / Avisos val. | Observaciones clave |
|---|---|---:|---:|---:|---:|---|---|
| `gemma3-4b` | P01 | 4.7 / 12.2 GB | 12 (2 beats) | 137.0 | 1 | 0 / 0* | Sobre-fragmenta (tomas de 0.8s), alucina ("dentro de la lampara"), filtra IDs (`LOC-1`) e ignora idioma `en`. **Descartado.** |
| `q38-9b` (`--reasoning off`) | P01 | 7.2 / 12.2 GB | 6 (1 beat) | **81.4** | 0 | 0 / 0 | Muy rapido y buena puesta en escena (6.5–10s), pero interpreto "nino astronauta" y mezclo ES/EN antes del fix de etapa 6. **Buen candidato rapido.** |
| `gemma4-26b` (sin `--reasoning off`) | P01 | 4.6 / 12.2 GB | 0 (trunco S3) | 190.9 | 0 | 1 / 0 | El razonamiento interno oculto agoto `max_tokens=2048` en etapa 3. **No usar sin `--reasoning off`.** |
| **`gemma4-26b` (`--reasoning off`)** | **P01** | **4.6 / 12.2 GB** | **5 (1 beat)** | 170.9 | 1 | **0 / 0** | **Mejor modelo local:** progresion de 5 planos (wide -> medium -> close_up -> detail -> MCU, 4–7s), 5/5 prompts en ingles limpio con descriptores canonicos repetidos literalmente y 0 fugas de IDs. **Candidato #1 local por defecto.** |
| **`gemini-3.8-flash` (cloud opcional)** | **P01** | **0 GB (cloud)** | **4 (1 beat)** | **56.4** | **0** | **0 / 0** | **Mejor resultado global y mas rapido:** 4 planos precisos (wide -> close_up -> detail -> OTS con cierre fisico de despedida, 4.5–6.5s), 4/4 prompts en ingles impecable, `store=False`. **Excelente opcion cloud secundaria.** |

*\*Corrida de `gemma3-4b` ejecutada antes de agregar los avisos `CLIP_DURATION_BELOW_MIN` y `LEAKED_BIBLE_ID`.*

## 5. Como ejecutar la comparativa

```powershell
# 1) Levantar el perfil en llama-server (desde E:\llama.cpp\launch\llama.ps1)
#    Ejemplo: .\llama.ps1 -Id q38-9b

# 2) Correr el harness desde X:\director
cd X:\director
uv run director-virtual check-server
uv run director-virtual eval-run --label q38-9b
```

Repetir con `q35-9b` y `gemma4-26b`, puntuar los archivos `eval/results/<modelo>_<fecha>/report.md` y registrar aqui el modelo por defecto elegido.
