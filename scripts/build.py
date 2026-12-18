import argparse
import os
import sys
from pathlib import Path

from openwrt_builder.build import BuildContext, build
from openwrt_builder.diagnostics import BuildRequestError


def main() -> int:
    parser = argparse.ArgumentParser(description="Build one configured test image on Linux.")
    parser.add_argument("--device", required=True)
    parser.add_argument("--channel", choices=["stable", "snapshot"], required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    args = parser.parse_args()

    # The metadata credential must never reach ImageBuilder subprocesses.
    token = os.environ.pop("RELEASE_METADATA_TOKEN", None)
    try:
        context = BuildContext(
            checkout=Path.cwd(),
            device=args.device,
            channel=args.channel,
            baseline=args.baseline,
            run_id=os.environ["GITHUB_RUN_ID"],
            attempt=os.environ["GITHUB_RUN_ATTEMPT"],
            git_sha=os.environ["GITHUB_SHA"],
            trigger=os.environ["GITHUB_EVENT_NAME"],
            release_member=os.environ["RELEASE_MEMBER"] == "true",
            migration=os.environ["MIGRATION"] == "true",
            override=os.environ["REQUESTED_CHANNEL"] != "configured",
            reason=os.environ.get("BUILD_REASON", ""),
        )
    except KeyError as exc:
        print(f"Missing build environment variable: {exc.args[0]}", file=sys.stderr)
        return 1
    try:
        build(context, token=token)
    except BuildRequestError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception:
        # Stage failures have a redacted report. Never echo raw tool exceptions.
        print("Candidate build failed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
