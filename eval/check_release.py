"""Verify the distributable Skill and synthetic case inventory; optionally build its ZIP."""
import argparse
import io
import json
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = json.loads((ROOT / "package.json").read_text())["version"]
ARCHIVE = ROOT / "distributions" / f"cyber-xiaowan-{VERSION}.zip"
LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)\)")


def local_links(path):
    for value in LINK.findall(path.read_text()):
        if value.startswith(("https://", "http://", "#")):
            continue
        yield (path.parent / value.split("#")[0]).resolve()


def contents():
    entry = ROOT / "SKILL.md"
    refs = set((ROOT / "references").glob("*.md"))
    assert refs == set(local_links(entry)), "entry and reference inventory disagree"
    sources = [entry, *sorted(refs)]
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        for source in sources:
            assert source.is_file() and not source.is_symlink(), source
            name = "cyber-xiaowan/" + source.relative_to(ROOT).as_posix()
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, source.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    return stream.getvalue(), sources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-zip", action="store_true")
    args = parser.parse_args()
    payload, sources = contents()
    for doc in [*sources, ROOT / "README.md", ROOT / "RELEASE_NOTES.md",
                *(ROOT / "eval").glob("*.md")]:
        for target in local_links(doc):
            assert target.is_relative_to(ROOT) and target.exists(), (doc.name, target.name)
    if args.build_zip:
        ARCHIVE.parent.mkdir(exist_ok=True)
        ARCHIVE.write_bytes(payload)
    with zipfile.ZipFile(ARCHIVE) as archive:
        assert archive.testzip() is None, "CRC failure"
        expected = {"cyber-xiaowan/" + p.relative_to(ROOT).as_posix(): p for p in sources}
        assert sorted(archive.namelist()) == sorted(expected), "unexpected ZIP inventory"
        for name, source in expected.items():
            assert archive.read(name) == source.read_bytes(), name
    cases = json.loads((ROOT / "eval/cases.json").read_text())
    assert len({c["id"] for c in cases}) == len(cases) >= 20
    assert len({c["turns"][0] for c in cases}) == len(cases)
    assert all(c["expect"] and c["fail"] and all(c["turns"])
               and c["tools"] in {"offline", "web"} for c in cases)
    print(f"{len(cases)} unique cases; local links valid; {len(sources)} ZIP members match source")


if __name__ == "__main__":
    main()
