"""Inspect authorized local video on demand using ClipFlow's reference detectors."""
import argparse
import json
from pathlib import Path

from clipflow.core.reference_intelligence import inspect_reference, render_videomd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--seconds", type=float, default=30.0)
    parser.add_argument("--score", type=Path, help="Optional separate, locally authorized score")
    parser.add_argument("--score-at", type=float, default=0.0, help="Score start on the reference timeline")
    parser.add_argument("--format", choices=("json", "card", "videomd"), default="json")
    parser.add_argument("--card", action="store_true", help="Alias for --format card")
    args = parser.parse_args()
    profile, cache = inspect_reference(
        args.video, args.cache_dir, seconds=args.seconds, score=args.score, score_at=args.score_at,
    )
    if args.format == "videomd":
        print(render_videomd(profile), end="")
    elif args.card or args.format == "card":
        print(json.dumps({"cache": cache, "reference": profile["card"]}, indent=2))
    else:
        print(json.dumps({"cache": cache, "reference": profile}, indent=2))


if __name__ == "__main__":
    main()
