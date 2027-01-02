"""A single picture out of a job.json, to check the scene or the speed of this machine:

python -m worker.still job.json picture.png [frame]
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from .blender import command, detect
from .config import Settings
from .pipeline import Pipeline


def main() -> None:
    source, target, *frame = sys.argv[1:]
    cfg = Settings()
    device = detect(cfg)
    print(f"Rendert mit: {device.name}", flush=True)
    with tempfile.TemporaryDirectory(dir=cfg.work_dir) as folder:
        pipeline = Pipeline(cfg, device, json.loads(Path(source).read_text()), Path(folder))
        job = pipeline.prepare()
        print(pipeline.log, end="", flush=True)
        which = ["--frame", frame[0]] if frame else []
        subprocess.run(command(cfg, str(job), "--still", str(Path(target).resolve()), *which), check=True)


if __name__ == "__main__":
    main()
