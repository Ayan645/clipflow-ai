"""Benchmark real MLX block inference and replay on a long generated mono WAV."""
import argparse
import json
from pathlib import Path
import resource
import subprocess
import tempfile
import time
import wave

from clipflow.services.transcription import TranscriptionService


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--speech", type=Path, required=True, help="Short authorized spoken audio sample.")
    parser.add_argument("--model", type=Path, required=True, help="Local MLX Whisper model directory.")
    parser.add_argument("--minutes", type=int, choices=range(3,241), metavar="3..240", default=240)
    parser.add_argument("--dense", action="store_true", help="Repeat speech throughout every minute.")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(args.speech), "-t", "20", "-ar", "16000",
                        "-ac", "1", str(root/"speech.wav")], check=True)
        with wave.open(str(root/"speech.wav")) as audio:
            speech = audio.readframes(audio.getnframes())
        if not speech:
            parser.error("The sample has no audio frames.")
        silence = bytes(32000*60)
        phrase = speech + bytes(32000)
        dense = (phrase*(len(silence)//len(phrase)+1))[:len(silence)]
        path = root/"long.wav"
        with wave.open(str(path),"wb") as out:
            out.setparams((1,2,16000,0,"NONE",""))
            for minute in range(args.minutes):
                if args.dense:
                    out.writeframes(dense)
                elif minute in (1, args.minutes-1):
                    out.writeframes(speech + silence[len(speech):])
                else:
                    out.writeframes(silence)
        service = TranscriptionService(None, None)
        first = None
        for label in ("cold", "resume"):
            started = time.monotonic()
            result = service._transcribe_wav(path, str(args.model.resolve(strict=True)), "mlx_whisper",
                                             language="en", checkpoint_dir=root/"blocks")
            segments = result["segments"]
            assert segments and segments[-1]["end_sec"] > (args.minutes-1)*60
            if first is None:
                first = result
            else:
                assert first == result
            print(json.dumps(dict(run=label, source_minutes=args.minutes, dense=args.dense,
                                 seconds=round(time.monotonic()-started,3),
                                 process_lifetime_peak_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1048576,1),
                                 blocks=len(list((root/"blocks").glob("*.json"))), segments=len(segments),
                                 first_start=segments[0]["start_sec"], last_end=segments[-1]["end_sec"])),flush=True)


if __name__ == "__main__":
    main()
