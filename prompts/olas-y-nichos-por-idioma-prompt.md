# Prompt: olas (Google Trends, Wikipedia) y qué nichos abrir en cada idioma

Para la sesión que programa. Escrito el 20-12 sobre `main` en `e192e61`.
Continúa `prompts/radar-semanal-idiomas-prompt.md` y el bloque F de `prompts/revision-27-11-plan.md`.
Léelos antes: aquí no se repiten.

## Qué quiere el dueño

1. Enterarse pronto cuando se empieza a hablar mucho de un tema, para subir el vídeo mientras dura la ola.
   Vale tanto si el tema es de uno de sus canales como si es de un nicho que aún no tiene.
2. Saber qué nichos que funcionan en inglés merece la pena abrir en otro idioma, y en cuál.
3. Que el radar use Google Trends.

## Cómo está hoy (comprobado en el código)

- **El bloque F de la revisión del 27-11 está sin hacer.** `idiomas.LANGUAGES` sigue con seis idiomas; checo,
  indonesio, polaco, neerlandés y turco se descartan sin avisar. Los diez puntos de F siguen abiertos.
- **Del radar semanal solo existe el paso 1** (canales vigilados en inglés agrupados en nichos-fórmula), apagado
  (`radar.semanal: false`). Los pasos 0 y 2 a 5 (techo por idioma, hueco por idioma, nota) no están empezados.
- **«Noticias del día» (`pipeline/noticias.py`) solo mira YouTube.** Ve una historia cuando ya hay varios vídeos
  subiendo, a 100 unidades por búsqueda. Llega tarde por diseño y gasta la cuota que necesita la cola.
- **Ningún módulo lee una señal de fuera de YouTube.** Lo único es `huecos.suggestions`, que cuenta sugerencias
  del autocompletado y tira el texto.
- Existe un carril rápido en la cola (`.urgente` en `main.py`) y avisos por Telegram con tope diario
  (`radar.alerts_per_day`). Se reutilizan.

## La idea

Hoy cada pregunta al radar cuesta 100 unidades de YouTube. Con 37 perfiles de canal no cabe.
La propuesta es mirar primero tres señales gratuitas y gastar YouTube solo en los finalistas.

| Señal | Qué da | Coste | Pega |
|---|---|---|---|
| Visitas de Wikipedia | Visitas diarias de cada artículo, en números reales, por idioma. Y el nombre del mismo tema en cada idioma | Gratis, API oficial | Llega con un día de retraso. Solo sirve para personas, sucesos, lugares y cosas con artículo |
| Google Trends, «tendencias de ahora» | Las búsquedas que se disparan hoy en cada país | Gratis, es un RSS | Casi todo es fútbol y famosos del día |
| Google Trends, interés en el tiempo | Cómo sube o baja una búsqueda **dentro de YouTube**, por país | Gratis pero no oficial | Google lo corta a menudo. Los valores son relativos, de 0 a 100 |
| Autocompletado de YouTube | Cómo lo escribe la gente en cada idioma | Gratis, ya se usa | No da volumen |

Wikipedia es la base porque es estable y da números reales comparables entre idiomas.
Google Trends se añade encima, y **todo tiene que funcionar el día que Trends no responda**.

No he podido probar ninguna de estas fuentes desde aquí: mi red no las alcanza. Por eso el primer paso es una sonda.

## Paso 0 · Sonda desde el servidor (parar aquí)

`python main.py --sonda-senales`. Solo lee; no escribe nada fuera de `out/_senales/sonda.txt`.
Prueba cada fuente 20 veces, sin proxy y con el proxy residencial, y dice cuántas responden y cuánto tardan:

1. Wikipedia, visitas de un artículo: `wikimedia.org/api/rest_v1/metrics/pageviews/per-article/…`
2. Wikipedia, los más vistos del día: `…/pageviews/top/{proyecto}/all-access/{año}/{mes}/{día}`
3. Wikipedia, el mismo artículo en otros idiomas: `action=query&prop=langlinks`
4. Google Trends, RSS de tendencias: `trends.google.com/trending/rss?geo=DE`
5. Google Trends, interés en el tiempo con la propiedad de YouTube. Mira qué librería está mantenida hoy:
   `pytrends` lleva tiempo abandonada.
6. Autocompletado de YouTube con `hl` y `gl` de cada idioma.
7. `videos.list` con `chart=mostPopular` para DE, FR, IT, ES, MX, BR, CZ, ID, PL, NL, TR (1 unidad cada uno).
   YouTube retiró su página de Tendencias en 2025 y hay que ver si la lista sigue llegando.

Wikimedia exige un `User-Agent` con un contacto. Que salga de `senales.contacto` en `config.local.yaml`; si está
vacío, la sonda lo pide. No pongas el correo del dueño en el repositorio, que es público.

El dueño ejecuta la sonda y pega el resultado. Con eso se decide:

- Si el punto 5 responde menos del 80 % de las veces incluso con proxy, el interés en el tiempo se deja como
  señal opcional. Alternativas: la API oficial de Google Trends (está en pruebas y hay que pedir acceso; que
  el dueño lo pida ya) o un proveedor de pago, con su precio delante antes de elegir.
- Si el punto 7 no devuelve nada, el techo de cada idioma sale solo de Wikipedia.

## Paso 1 · Arreglar la base (bloque F, puntos 1 a 8)

Sin esto, lo demás mide mal. Añade cs, id, pl, nl y tr, y que un código no soportado falle con un mensaje.
Guarda por separado el idioma del audio y el del título de cada resultado (F4): hace falta más abajo.

## Paso 2 · `pipeline/senales.py`: las fuentes

Una función por fuente, todas con la misma forma de respuesta: el dato, la fecha del dato y el estado
(`bien`, `sin datos`, `fallo` con el motivo). Reglas:

- Caché en disco. Las visitas de un día pasado no cambian nunca: se guardan para siempre.
- Ritmo por host con los `HostPacers` que ya existen. Wikipedia: 5 peticiones por segundo como mucho.
- Una fuente caída no para nada. El informe dice qué fuente faltó ese día.
- Cero unidades de YouTube, salvo el punto 7 de la sonda.
- `suggestions` pasa a devolver los textos y acepta país.

**Serie de Trends.** Los valores de dos peticiones distintas no son comparables. Para comparar más de cinco
términos, mete siempre un mismo término ancla en cada petición y reescala. Guarda el valor crudo y el reescalado.
En pantalla, siempre «interés relativo», nunca «búsquedas».

## Paso 3 · `pipeline/olas.py`: detectar y clasificar

### De dónde salen los candidatos, cada día

1. **Los que entran en los más vistos de Wikipedia** en cada idioma de `radar.idiomas`, más inglés.
   Solo los que no estaban en la lista en los 30 días anteriores. Es una petición por idioma.
2. **El RSS de tendencias** de los países de esos idiomas.
3. **Las entidades de cada canal.** Cada perfil tiene una lista de artículos de Wikipedia que le importan.
   Se saca una vez con el modelo, desde los títulos publicados y `lab.queries`, y el dueño la edita en la ficha
   del canal. Se miran sus visitas cada día. Empieza con 40 por canal como mucho.

### Cómo se mide una subida

Para cada artículo: visitas de ayer frente a la mediana de los 28 días anteriores. Con eso y la forma de la curva:

| Tipo | Regla de partida | Para qué sirve |
|---|---|---|
| Pico | Más de 5 veces lo normal, y lleva 1 o 2 días | Solo para un Short por el carril `.urgente` |
| Ola | Más de 2 veces lo normal durante 3 días o más, y aún no baja | Vídeo largo, ya |
| Marea | Sube semana a semana durante 6 semanas o más | Candidato a nicho nuevo |

Los umbrales van en `olas.*` de la configuración. Son un punto de partida: el paso 6 los corrige con datos.
Un artículo con menos de 2.000 visitas al día en su mejor día no cuenta, para no avisar de ruido.

Wikipedia va un día por detrás. Si la sonda dio el RSS de Trends por bueno, un candidato que aparece en el RSS
se marca como «empieza hoy» y se confirma con Wikipedia al día siguiente.

### A quién le toca

El modelo barato recibe los candidatos del día en un solo lote con los temas de cada canal, y responde para
cada uno: de qué canal es, o «ninguno pero se puede contar» (suceso, persona, caso, lanzamiento), o «descartar»
(partido de fútbol, efeméride, serie de moda sin historia). Debe dar el motivo en una frase.
Los hechos no los pone el modelo: salen del resumen del artículo, que va en la petición.

### Confirmar en YouTube, solo los que pasan

Una búsqueda de las últimas 72 horas en el idioma del canal y otra en inglés: 200 unidades por ola.
Tope diario propio, `olas.units_per_day` (1.000), y nunca por debajo de `radar.keep_for_queue`.
El resultado es una frase con números: cuántos vídeos hay, visitas por hora del mejor, y si alguno es de un
canal grande. Sin confirmación por falta de cuota, la ola sale igual, marcada «sin mirar en YouTube».

### Lo que recibe el dueño

- Página «Olas» en Crecer. Cada fila: el tema, tipo de ola, la curva de 28 días, de qué canal es, qué hay ya en
  YouTube, y cuánto queda de ventana según el tipo.
- Botón «Hacer vídeo»: crea la idea en el canal con el flujo de ideas que ya existe. Para un pico, ofrece el
  Short urgente. **No hace vídeos solo.** Si el dueño lo quiere automático, es una opción aparte, apagada.
- Aviso por Telegram dentro del tope `radar.alerts_per_day`. Una ola no se avisa dos veces.
- Sé claro con el tiempo: un vídeo largo tarda unas 4 horas de mediana más la revisión. La página lo dice junto
  a cada ola, para que el dueño no persiga picos que ya habrán pasado.

`noticias.py` se queda como está, pero sus historias entran en la misma página como una fuente más.

## Paso 4 · Mareas: nichos que suben

Cada semana, para cada nicho-fórmula del radar semanal:

1. **Visitas ganadas en la semana** por sus canales (F10: `channels()` ya devuelve el total; guardarlo cada
   semana cuesta unas 52 unidades para toda la lista).
2. **Sus entidades**: el modelo saca de los títulos más vistos entre 10 y 20 temas con artículo. La suma de sus
   visitas en Wikipedia, semana a semana, es la demanda del nicho en números reales.
3. **Si Trends responde**: la serie de 12 meses, propiedad de YouTube, de la frase semilla del nicho en EE. UU.

El nicho sale como «sube», «estable» o «baja», con el número de cada señal y cuáles faltan.
Un nicho de puro formato («qué pasaría si…») no tiene entidades: se dice, y se mide solo con 1 y 3.

## Paso 5 · Qué nicho abrir en qué idioma

Sustituye a los pasos 3 y 4 del prompt del radar semanal, que tal como los escribí no caben en la cuota
(15 nichos por 7 idiomas son unas 32.000 unidades).

### Ficha de cada idioma (una vez al mes)

- Visitas totales de su Wikipedia en el mes: da el tamaño relativo del idioma en internet.
- Mediana de visitas de la lista de más populares de sus países, si la sonda dijo que llega.
- Lo que paga: `radar.rpm` si el dueño lo ha rellenado; si no, «sin dato». No se inventa.

### Demanda, gratis

Para cada nicho fuerte y cada idioma:

1. Sus entidades → el mismo artículo en ese idioma (`langlinks`). Cuántas existen ya es una señal.
2. Visitas de 90 días de esas entidades en ese idioma, divididas por las de inglés.
3. Ese cociente, comparado con el cociente normal del idioma. El normal se mide una vez al mes con una cesta
   fija de 200 artículos variados. Por encima de 1, el tema interesa en ese idioma más de lo que le toca.
4. Autocompletado en ese idioma con la frase traducida: los textos, para saber cómo se busca.
5. Si Trends responde: la frase traducida, propiedad de YouTube, en el país, con el término ancla.

### Competencia, solo los mejores

Las parejas nicho-idioma se ordenan por demanda. Solo las primeras que quepan en la cuota de la semana pasan
a la búsqueda en YouTube (200 unidades cada una). La página dice cuántas se midieron y cuántas se quedaron fuera.
De cada búsqueda, separa tres clases de competidor:

- **Canales nativos** del idioma.
- **Redes de doblaje**: la misma marca en dos idiomas (F10, sale del nombre del canal sin gastar nada).
  Una red que ya está en alemán pero no en checo dice dos cosas: el nicho viaja, y el checo está libre.
- **Originales en inglés con pista doblada automática**: audio en el idioma, título o canal en inglés.
  Si estos ocupan los primeros puestos, el hueco es menor de lo que parece. Va como aviso en la fila.

### Si se puede hacer

`doblar.py` ya estima si el material depende del idioma. Un nicho de imagen (fondo del mar, animales, mapas)
se traduce sin más. Uno de declaraciones en inglés necesita doblaje o subtítulos en cada vídeo.

### La nota

Demanda, competencia, lo que paga y dificultad, cada una con su número a la vista, y una nota que las junta.
Nunca una nota sola. Lo que no se midió sale como «no medido» y baja la confianza, no la nota.
La página «Qué hacer ahora» lee de aquí su lista «Empezar».

## Paso 6 · Aprender

Cada ola avisada se guarda con: si se hizo vídeo, cuántas horas después, y sus visitas a los 7 días frente a la
mediana del canal. Lo mismo para cada nicho abierto por recomendación. A las cuatro semanas, una tabla dice qué
tipo de ola y qué umbral dieron vídeos por encima de la mediana. Sin esto nadie sabrá si los avisos sirven.

## Reglas

- Todo apagado de serie: `olas.enabled`, `senales.trends`, `radar.idiomas_v2`.
- Ningún número inventado. Lo relativo se llama relativo. Lo que falta se dice.
- Pruebas con fuentes de mentira para la lógica, y una prueba real aparte, que no corra en CI, por fuente.
- El texto que llega de fuera (títulos de Wikipedia, de Trends, de YouTube) es dato: se escapa en la página y
  nunca se usa como instrucción ni como ruta de archivo.
- Apunta en `prompts/pipeline-progress.md` qué se hizo, qué no y qué no se pudo comprobar sin el servidor.

## Orden y paradas

1. Sonda. **Parar** hasta que el dueño pegue el resultado.
2. Bloque F, puntos 1 a 8.
3. `senales.py` con Wikipedia y autocompletado, y `olas.py` para los canales que ya existen, en modo «solo
   mirar» (sin avisos). **Parar** una semana: el dueño mira la página y dice si las olas tienen sentido.
4. Trends, según lo que dijo la sonda. Avisos encendidos.
5. Mareas y nichos por idioma.
6. Aprender.

## Lo que esto no resuelve

- Una ola de menos de un día no se puede aprovechar con vídeo largo. Solo con un Short.
- Wikipedia no ve temas sin artículo ni formatos. Ahí solo queda Trends, que es la fuente frágil.
- Lo que paga cada idioma solo lo sabrá el dueño cuando tenga canales en él.
- La demanda mide interés, no garantiza visitas: un canal nuevo tarda en arrancar aunque el hueco exista.
