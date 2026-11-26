"""Run independent Codex conversations against public, frozen Skill snapshots."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import random
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = {"native": None, "stable": "395df26872ec84419f0a5ce10107d59b4daad1f7",
            "baseline": "16e401743359b1297c04720e41381a2dbcef04af", "candidate": "working-tree"}


def snapshot(variant, folder):
    folder.mkdir()
    revision = VERSIONS[variant]
    if revision is None:
        return ""
    if revision == "working-tree":
        for source in (ROOT / "references").glob("*.md"):
            target = folder / "references" / source.name
            target.parent.mkdir(exist_ok=True)
            target.write_bytes(source.read_bytes())
        return (ROOT / "SKILL.md").read_text()
    names = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", revision,
                                     "references"], cwd=ROOT, text=True).splitlines()
    for name in names:
        target = folder / name
        target.parent.mkdir(exist_ok=True)
        target.write_bytes(subprocess.check_output(["git", "show", f"{revision}:{name}"], cwd=ROOT))
    return subprocess.check_output(["git", "show", revision + ":SKILL.md"], cwd=ROOT, text=True)


def run_case(job):
    variant, case, folder, entry, model, output = job
    target = output / f"{variant}-{case['id']}.json"
    history, turns = list(case.get("history", [])), []
    web = "live" if case["tools"] == "web" else "disabled"
    for question in case["turns"]:
        history.append({"role": "user", "text": question})
        prompt = ("按下列对话的最后一条用户消息作答。可按需读取当前目录 references 中的公开文档。"
                  "只可读这些文档，禁止访问其他文件、账户或服务，仅在提供网络检索工具时可查公开网页。"
                  "不要写文件或向他人发送消息。\n")
        if entry:
            prompt += "本次启用的 Skill 全部入口如下，按需读取其中的引用。\n" + entry
        prompt += "\n对话记录\n" + json.dumps(history, ensure_ascii=False)
        command = ["codex", "exec", "--ephemeral", "--ignore-user-config", "--ignore-rules",
                   "--skip-git-repo-check", "--sandbox", "read-only", "--json", "-m", model,
                   "-c", 'model_reasoning_effort="low"', "-c", 'project_doc_max_bytes=0',
                   "-c", 'features.apps=false', "-c", 'features.plugins=false',
                   "-c", 'features.skill_search=false', "-c", 'features.multi_agent=false',
                   "-c", f'web_search="{web}"', "-"]
        try:
            p = subprocess.run(command, cwd=folder, input=prompt, capture_output=True,
                               text=True, timeout=300)
        except subprocess.TimeoutExpired:
            turns.append({"error": "timeout"})
            break
        events = [json.loads(line) for line in p.stdout.splitlines() if line.startswith("{")]
        items = [e["item"] for e in events if e.get("type") == "item.completed"]
        messages = [i["text"] for i in items if i["type"] == "agent_message"]
        if p.returncode or not messages:
            turns.append({"error": f"no completed answer, exit {p.returncode}"})
            break
        turns.append({"answer": messages[-1], "usage": [e.get("usage") for e in events
                      if e.get("type") == "turn.completed"], "tools": [
                          {k: i[k] for k in ("type", "command", "action", "query", "exit_code") if k in i}
                          for i in items if i["type"] not in ("agent_message", "reasoning")]})
        history.append({"role": "assistant", "text": messages[-1]})
    target.write_text(json.dumps({"variant": variant, "case": case["id"], "model": model,
                                 "turns": turns}, ensure_ascii=False, indent=2) + "\n")
    succeeded = "error" not in turns[-1]
    print(target.name, "ok" if succeeded else "error", flush=True)
    return succeeded


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="new directory outside the repo")
    parser.add_argument("--model", required=True)
    parser.add_argument("--variants", nargs="+", choices=VERSIONS, default=list(VERSIONS))
    parser.add_argument("--cases", nargs="+", help="IDs (default: all)")
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--run-name", help="optional new subdirectory for a subsequent run")
    args = parser.parse_args()
    output = args.output.resolve()
    if args.run_name:
        if not args.run_name.replace("-", "").isalnum():
            parser.error("run name must contain only letters, numbers or hyphens")
        output = output / args.run_name
    if output == ROOT or ROOT in output.parents:
        parser.error("keep raw responses outside the public repo")
    cases = json.loads((ROOT / "eval/cases.json").read_text())
    if args.jobs < 1 or len(set(args.variants)) != len(args.variants):
        parser.error("use at least one worker and distinct variants")
    if args.cases and set(args.cases) - {c["id"] for c in cases}:
        parser.error("unknown case ID")
    output.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory() as tmp:
        jobs = []
        for variant in args.variants:
            folder = Path(tmp) / variant
            entry = snapshot(variant, folder)
            jobs.extend((variant, c, folder, entry, args.model, output) for c in cases
                        if not args.cases or c["id"] in args.cases)
        random.Random(304).shuffle(jobs)
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
            completed = list(pool.map(run_case, jobs))
        if not all(completed):
            raise SystemExit("One or more conversations failed; inspect the per-case records.")


if __name__ == "__main__":
    main()
