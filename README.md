# Розумна теплиця

Навчальний проєкт курсу «Архітектури мультимедійних та смартсистем». Система спостереження за однією теплицею поєднує відео рослин і телеметрію ґрунту та мікроклімату. Оператор може переглянути відеофрагмент і історію показів. Периферійний вузол накопичує прийняту телеметрію, коли зв’язок із сервером перерваний.

## Матеріали лабораторних

| Робота | Звіти | Реалізація та результати |
| --- | --- | --- |
| **ЛР №1. Архітектура** | [Вимоги](docs/requirements.md), [сценарії якості](docs/quality-scenarios.md) | [Три архітектурні діаграми](docs/diagrams/README.md), [ADR 0001](docs/adr/0001-podannia.md), [0002](docs/adr/0002-video.md), [0003](docs/adr/0003-telemetriia.md) |
| **ЛР №2. Відеоконвеєр і HLS** | [Конвеєр і порівняння кодеків](docs/pipeline.md), [звіт QoE](docs/qoe.md) | [Код конвеєра](pipeline/pipeline.py), [HLS-плеєр](stream/player.html), [кодування CSV](results/encoding.csv), [QoE CSV](results/qoe.csv) |
| **ЛР №3. MQTT і розгортання** | [Телеметрія](docs/telemetry.md), [розгортання й експерименти](docs/deployment.md) | [Код сенсорів і шлюзу](smart/), [навантаження CSV](results/load.csv), [графік затримки](results/latency.png) |

## ЛР №1. Архітектурний опис

- [Контекст, реєстр даних і вимоги](docs/requirements.md)
- [Архітектурні подання й відповідності](docs/diagrams/README.md)
- [Контекстна](docs/diagrams/context.svg), [компонентна](docs/diagrams/components.svg) і [діаграма розгортання](docs/diagrams/deployment.svg)
- [Сценарії атрибутів якості](docs/quality-scenarios.md)
- Архітектурні рішення [0001 — подання](docs/adr/0001-podannia.md), [0002 — відео](docs/adr/0002-video.md) і [0003 — телеметрія](docs/adr/0003-telemetriia.md)

SVG відкриваються у браузері. Для оновлення діаграми з джерела Mermaid виконайте `npx --package @mermaid-js/mermaid-cli mmdc -i docs/diagrams/context.mmd -o docs/diagrams/context.svg` і підставте назву потрібного подання.

## ЛР №2. Відеоконвеєр і HLS

- [Джерело, відтворення експерименту та порівняння кодеків](docs/pipeline.md)
- [HLS, мережеві профілі й звіт QoE](docs/qoe.md)
- [ADR 0004 — потокове передавання](docs/adr/0004-potokove-peredavannia.md)
- [Вимірювання кодування](results/encoding.csv) і [шість прогонів QoE](results/qoe.csv)

Медіафайли та сегменти генеруються локально, маніфести зберігаються в Git. Для повного відтворення потрібні Python 3.12, браузер Chrome або Edge і Bash. На Windows можна використати Git Bash. Python-залежності для конвеєра встановлюються з `pipeline/requirements.txt`. Плеєр із мережевими профілями запускається командою `python stream/serve_player.py`. Для повтору автоматичних вимірювань через Chrome DevTools потрібний Playwright у тому ж Python-середовищі.

## ЛР №3. MQTT і розподілене розгортання

- [Теми, схема повідомлення й перевірка з внесеними збоями](docs/telemetry.md)
- [Інструкція розгортання, розрив зв’язку й масштабованість](docs/deployment.md)
- Архітектурні рішення [0005 — шаблони MQTT](docs/adr/0005-mqtt-shablony.md) і [0006 — мова і стек](docs/adr/0006-mova-i-stek.md)
- [Вимірювання навантаження](results/load.csv) і [графік затримки та втрат](results/latency.png)

Для запуску в контейнерах потрібні Docker і Docker Compose. Окремий локальний режим відтворює мережеву схему двома процесами Mosquitto без контейнерних ресурсних квот. Сирі відео, сегменти, SQLite і робочі журнали виключено з Git.
