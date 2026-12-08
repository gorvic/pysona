# PySona

**Українська** | [English](README.en.md)

Неофіційний Python SDK для API синтезу мовлення SONA. Версія 1.0.0 — перший публічний реліз.

PySona підтримує одиночний і паралельний синтез, завантаження MP3 та субтитрів, отримання інформації про обліковий запис і відновлення завантажень за ID завдання. Увесь виробничий код міститься в `pysona.py`. Потрібен Python 3.12+; єдина зовнішня залежність — `httpx`.

## Встановлення

У корені розпакованого репозиторію:

```sh
python -m pip install .
```

Або скопіюй `pysona.py` до власного проєкту та встанови залежність із `requirements.txt`:

```sh
python -m pip install -r requirements.txt
```

## Швидкий старт

Збережи API-ключ у змінній середовища `SONA_API_KEY`, а ID доступного голосу — у `SONA_VOICE_ID`. Не додавай ключ до репозиторію. Каталог призначення має існувати.

```python
import os
from pathlib import Path

from pysona import Sona

output = Path("audio")
output.mkdir(exist_ok=True)

with Sona.connect(
    api_key=os.environ["SONA_API_KEY"],
    voice=os.environ["SONA_VOICE_ID"],
    save_path=output,
    subtitles_format="srt",
) as sona:
    result = sona.synthesize("Hello, world!", "hello.mp3", language="en")
    print(result)
```

`synthesize()` очікує завершення синтезу та збереження файлів. Запит до реального API може витрачати кредити.

## Синтез із файлів

У відкритому контексті клієнта використовуй `file` замість `text`. Якщо `path` не задано, файл з іменем джерела та розширенням `.mp3` зберігається в `save_path` (або поточному каталозі).

```python
sona.synthesize(file="./scripts/story.txt")
sona.enqueue(file="./scripts/next.txt", path="next.mp3", encoding="utf-8")
sona.wait()
```

Готовий до запуску приклад — [example.py](example.py). Задай зазначені вище змінні середовища та виконай `python example.py`; це звернення до реального API, яке може витрачати кредити.

## Паралельна генерація

```python
with Sona.connect(api_key=key, voice=voice_id, subtitles_format="srt") as sona:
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
