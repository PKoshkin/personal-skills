#!/usr/bin/env python3
"""Build the local preview of the cooking page.

Writes, next to this file:
- page.dev.html: assets/cook-page.html with the stand-in runtime (dev-runtime.js) in place of <!--RUNTIME-->;
- seed.json: the test cook (seed-test.json) plus every archived cook in data/ninja-foodi/cooks/, as db documents.

Serve this folder on 127.0.0.1 and open page.dev.html?reset to start from the seed.
"""
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
SKILL = HERE.parent
REPO = SKILL.parent.parent
COOKS = REPO / "data" / "ninja-foodi" / "cooks"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def cook_docs(folder):
    """The db documents of one archived cook, keyed by path."""
    cid = folder.name
    docs = {f"cooks/{cid}": read(folder / "meta.json")}
    if (folder / "recipe.json").exists():
        docs[f"cooks/{cid}/data/recipe"] = read(folder / "recipe.json")
    if (folder / "progress.json").exists():
        docs[f"cooks/{cid}/data/progress"] = read(folder / "progress.json")
    if (folder / "log.json").exists():
        for chunk, body in read(folder / "log.json").items():
            docs[f"cooks/{cid}/log/{chunk}"] = body
    return docs


def main():
    page = (SKILL / "assets" / "cook-page.html").read_text(encoding="utf-8")
    if "<!--RUNTIME-->" not in page:
        raise SystemExit("cook-page.html has no <!--RUNTIME--> marker")
    dev = page.replace("<!--RUNTIME-->", '<script src="dev-runtime.js"></script>', 1)
    (HERE / "page.dev.html").write_text(dev, encoding="utf-8")
    seed = read(HERE / "seed-test.json")
    for meta in sorted(COOKS.glob("*/meta.json")):
        seed.update(cook_docs(meta.parent))
    (HERE / "seed.json").write_text(json.dumps(seed, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"page.dev.html and seed.json written: {len(seed)} documents")


if __name__ == "__main__":
    main()
