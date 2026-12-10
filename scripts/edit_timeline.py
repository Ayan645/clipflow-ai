"""Create a new graphics revision, restore its parent, or export a Style Studio PATCH body."""
import argparse
import json
from pathlib import Path

from pydantic import BaseModel, Field

from clipflow.core.graphics_timeline import GraphicsTimeline


class Revision(BaseModel):
    current: GraphicsTimeline
    parents: list[GraphicsTimeline] = Field(default_factory=list, max_length=200)


def load_revision(path):
    data = json.loads(path.read_bytes())
    if "current" in data:
        return Revision.model_validate(data)
    return Revision(current=GraphicsTimeline.model_validate(data))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--edit")
    action.add_argument("--undo", action="store_true")
    action.add_argument("--studio-patch", type=Path, metavar="CURRENT_STYLE_JSON",
                        help="Merge position into the clip's existing style overrides.")
    args = parser.parse_args()
    revision = load_revision(args.input)
    if args.edit:
        result = Revision(current=revision.current.edit(args.edit), parents=[*revision.parents, revision.current])
    elif args.undo:
        if not revision.parents:
            parser.error("The timeline has no earlier revision.")
        result = Revision(current=revision.parents[-1], parents=revision.parents[:-1])
    else:
        result = revision.current.studio_patch()
        result["style_overrides"] = json.loads(args.studio_patch.read_bytes()) | result["style_overrides"]
    payload = result.model_dump() if isinstance(result, Revision) else result
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(payload, output, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
