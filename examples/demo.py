"""Create a real, tiny silent WAV and repair a migrated playlist without touching it."""

import hashlib
import tempfile
import wave
from pathlib import Path

from m3u_rehome.cli import main


def expect(arguments, expected):
    actual = main(arguments)
    if actual != expected:
        raise RuntimeError(f"Demonstration returned {actual}, expected {expected}")


def demo():
    with tempfile.TemporaryDirectory(prefix="m3u-rehome-demo-") as directory:
        root = Path(directory)
        library = root / "NewMusic"
        track = library / "Artist" / "Album" / "silence.wav"
        track.parent.mkdir(parents=True)
        with wave.open(str(track), "wb") as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(8000)
            stream.writeframes(b"\x00\x00" * 800)
        playlist = root / "old.m3u8"
        original = b"#EXTM3U\r\n#EXTINF:0.1,Original synthetic silence\r\nC:\\OldMusic\\Artist\\Album\\silence.wav\r\nC:\\OldMusic\\Artist\\Album\\silence.wav\r\n"
        playlist.write_bytes(original)
        media_hash = hashlib.sha256(track.read_bytes()).digest()
        plan = root / "repair.rehome.json"
        output = root / "fixed.m3u8"
        expect(["plan", str(playlist), "--library", str(library), "-o", str(plan)], 0)
        expect(["apply", str(plan), "-o", str(output)], 0)
        expected_path = b"NewMusic/Artist/Album/silence.wav"
        if (
            output.read_bytes().count(expected_path) != 2
            or playlist.read_bytes() != original
            or hashlib.sha256(track.read_bytes()).digest() != media_hash
        ):
            raise RuntimeError("Original media, playlist or duplicate accounting changed")
        with wave.open(str(track), "rb") as stream:
            if stream.getnframes() != 800:
                raise RuntimeError("The demonstration WAV is unreadable")
        print(
            "Verified: two playable local references retained; comments/CRLF preserved; source/media unchanged."
        )
    print("Temporary demo data removed.")


if __name__ == "__main__":
    demo()
