"""Demonstrate single and concurrent speech synthesis."""

from pathlib import Path

from pysona import Sona

API_KEY = "your-api-key"
VOICE_ID = "your-voice-id"
CONNECTIONS_LIMIT = 1
TEXT = "Hello, world!"
FILE = "./hello.txt"


def main() -> None:
    """Run speech synthesis examples."""
    output = Path("audio")
    output.mkdir(exist_ok=True)

    with Sona.connect(
        api_key=API_KEY,
        voice=VOICE_ID,
        save_path=output,
        max_concurrent_jobs=CONNECTIONS_LIMIT,
    ) as sona:
        if CONNECTIONS_LIMIT == 1:
            print(sona.synthesize(TEXT, "hello.mp3"))
        else:
            sona.enqueue(f"{TEXT} First example.", "hello_first.mp3")
            sona.enqueue(f"{TEXT} Second example.", "hello_second.mp3")
            sona.enqueue(f"{TEXT} Third example.", "hello_third.mp3")

            for event in sona.events():
                print(event)

        if Path(FILE).is_file():
            print(sona.synthesize(file=FILE, path="hello_from_file.mp3", language="en"))


if __name__ == "__main__":
    main()
