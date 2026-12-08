# PySona

**Українська** | [English](README.en.md)

Неофіційний Python SDK для API синтезу мовлення SONA. Поточна версія: 1.0.1.

PySona підтримує одиночний і паралельний синтез, завантаження MP3 та субтитрів, отримання інформації про обліковий запис і відновлення завантажень за ID завдання. Увесь виробничий код міститься в `pysona.py`. Потрібен Python 3.12+; єдина зовнішня залежність — `httpx`.

## Встановлення

У корені розпакованого репозиторію:

```sh
python -m pip install .
```

Альтернативний спосіб — копіювання автономного модуля `pysona.py` до проєкту та встановлення залежності з `requirements.txt`:

```sh
python -m pip install -r requirements.txt
```

## Швидкий старт

У прикладі наведено умовні значення API-ключа та ID голосу. Реальні облікові дані не повинні потрапляти до системи контролю версій. Каталог призначення має існувати.

```python
from pathlib import Path

from pysona import Sona

output = Path("audio")
output.mkdir(exist_ok=True)

with Sona.connect(
    api_key="your-api-key",
    voice="your-voice-id",
    save_path=output,
    subtitles_format="srt",
) as sona:
    result = sona.synthesize("Hello, world!", "hello.mp3", language="en")
    print(result)
```

`synthesize()` очікує завершення синтезу та збереження файлів. Запит до реального API може витрачати кредити.

## Синтез із файлів

У відкритому контексті клієнта параметр `file` визначає локальний вхідний файл замість `text`. Якщо `path` не задано, файл з іменем джерела та розширенням `.mp3` зберігається в `save_path` (або поточному каталозі).

```python
sona.synthesize(file="./scripts/story.txt")
sona.enqueue(file="./scripts/next.txt", path="next.mp3", encoding="utf-8")
sona.wait()
```

Автономний приклад [example.py](example.py) містить налаштування `API_KEY`, `VOICE_ID`, `CONNECTIONS_LIMIT`, `TEXT` та `FILE` на початку файла. Значення `CONNECTIONS_LIMIT = 1` демонструє одиночний синтез; більше додатне ціле число — синтез через чергу. Синтез із файла демонструється лише за наявності вхідного файла. Команда `python example.py` звертається до реального API та може витрачати кредити.

## Паралельна генерація

`max_concurrent_jobs: int = 1` — необов’язковий іменований параметр підключення обох клієнтів. За відсутності або некоректного значення (зокрема `None`, логічних значень, рядків, нецілих чисел та цілих чисел менше одиниці) застосовується послідовний режим без винятку. Додатне ціле число більше одиниці обмежує паралельність одного клієнта. Серверна місткість запитується лише для черги з принаймні двома завданнями, які потребують синтезу, за локального ліміту більше одиниці. Одиночний синтез і послідовні черги не запитують інформацію про обліковий запис чи активність; серверні обмеження частоти запитів залишаються чинними.

```python
with Sona.connect(
    api_key=key,
    voice=voice_id,
    subtitles_format="srt",
    max_concurrent_jobs=2,
) as sona:
    sona.enqueue("First", "001.mp3")
    sona.enqueue("Second", "002.mp3", subtitles_format="vtt")
    sona.enqueue("Third", "003.mp3", subtitles_format=None)

    for event in sona.events():
        print(event)
```

`enqueue()` лише додає завдання до локальної черги. Виконання починається під час ітерації `events()` або виклику `wait()`. Події `sent`, `done`, `failed`, `skipped` відображають фактичний перебіг роботи.

Для асинхронних застосунків доступний `AsyncSona` з тим самим набором операцій. Докладні приклади, параметри, винятки та обмеження — у [посібнику](MANUAL.md).

## Розробка

```sh
python -m pip install -r requirements.dev.txt
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m mypy pysona.py
```

Тести використовують HTTP-моки та не витрачають кредити. Див. [CONTRIBUTING.md](CONTRIBUTING.md), [DESIGN.md](DESIGN.md), [AUDIT.md](AUDIT.md) та [CHANGELOG.md](CHANGELOG.md).

## Статус

Це незалежний SDK, не офіційна бібліотека SONA. Автоматизовані тести використовують моки HTTP; повна перевірка всіх можливостей на реальному API не проводилася.

PySona передає параметри синтезу без змін і залишає їх валідацію SONA. Наявні файли типово зберігаються (`overwrite=False`). Операційні помилки повертаються через результати та події; бібліотека їх не друкує.
