---
name: buscar-conocimiento
description: >
  PRIMER PASO OBLIGATORIO (antes de memu-recall, rg o el historial de WhatsApp) para cualquier
  pregunta de "¿por qué…?", "¿qué es…?", "¿cómo está/se hizo…?" sobre su trabajo (apps, portales, motor de precios, correo…),
  sus proyectos propios, las máquinas de Pau
  (HP, ASUS, PC, servidor), el propio Jarvis o decisiones pasadas. Busca en las memorias de Claude
  (lo más completo y al día), el manual de Jarvis y los docs de los proyectos; devuelve trozos con
  su fichero y fecha para citarlos.
---

# buscar-conocimiento (RAG)

```bash
buscar-conocimiento "pregunta en lenguaje natural"            # 5 resultados
buscar-conocimiento "pregunta" -k 8                            # más resultados
buscar-conocimiento "pregunta" --fuente claude-memoria         # o jarvis-manual | trabajo-docs | proyectos-docs
```

Cómo usarlo bien:
- Pregunta con las palabras de Pau y nombres propios (ASUS, published_price…). Si no sale, reformula una vez.
- Contesta SOLO con lo que digan los resultados y **cita la fuente**: «(según `motor-precios-v21-aplicado.md`)».
- Las memorias tienen fecha: si dos dicen cosas distintas, **manda la más reciente** (fecha en el nombre o en el
  texto; «v2.1 aplicado 8/10» gana a «documento 6/10»). No mezcles versiones viejas en la respuesta.
- Si el resultado apunta al fichero correcto pero el trozo no trae la cifra: `cat <fichero>` (es local, aquí mismo),
  NO busques por SSH ni en otras máquinas.
- Lo que encuentres aquí pesa más que lo que creas recordar: si contradice tu idea, corrige tu idea.
- Lo que sale es conocimiento guardado, no el estado en vivo: para «¿está encendido ahora…?» compruébalo con sus comandos.
- Los secretos están tapados ([SECRETO]); nunca intentes sacarlos de aquí.

Estado / mantenimiento: `curl -s 127.0.0.1:18852/health` · reindexa solo cada 15 min (`jarvis-rag-index.timer`).
Detalle técnico: `~/jarvis-control/rag/README.md`.
