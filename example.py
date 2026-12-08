"""Run a single live synthesis with your own SONA credentials (may consume credits)."""

import os
from pathlib import Path

from pysona import Sona


def main() -> None:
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

        # To synthesize a local text file instead:
        # sona.synthesize(file="story.txt", language="en")

        # To run a batch instead:
        # sona.enqueue(file="first.txt", language="en")
        # sona.enqueue("Second text", "second.mp3", language="en")
        # for event in sona.events():
        #     print(event)


if __name__ == "__main__":
    main()
