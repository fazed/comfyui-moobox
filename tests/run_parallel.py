"""Run the Python tests as one process per module, several at a time: `python tests/run_parallel.py [-j N] [--smoke | --changed [BASE]] [--dry-run] [module ...]`.

Every process gets its own temporary folder. Modules whose names end in `_load` measure time against a limit: they run alone after the
others, as their own lane, and a failing one is run once more. `--smoke` runs a short set of fast modules. `--changed` picks the tests
for the files changed since BASE (default master, plus uncommitted and untracked files) and prints why; a file it cannot place runs
everything. The exit code is 0 only when everything passed; `python -m unittest discover -s tests -p "test_*.py"` still works.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

TESTS = Path(__file__).resolve().parent
PACK = TESTS.parent
UI = PACK / "ui"

# Fast modules over the nodes and their logic, the HTTP guards, the route wiring, the settings, the library listing, the metadata sync, the README
# and the text of the tracked files.
SMOKE = ["test_jobs", "test_logic", "test_lora_family", "test_manager_guard", "test_manager_library", "test_manager_route_coverage", "test_manager_routes",
         "test_manager_settings", "test_manager_sync", "test_nodes", "test_public_clean", "test_readme_sync", "test_routes"]
# Scans every tracked file, so any change can break it.
EVERY_CHANGE = "test_public_clean"

# Files the whole pack or the test setup depends on: a change here runs everything.
SHARED = {
    "__init__.py", "nodes.py", "logic.py", "migrate_workflow.py", "package.json", "bun.lock",
    "manager/__init__.py", "manager/comfy.py", "manager/devserver.py", "manager/fakes.py",
    "manager/core/__init__.py", "manager/core/db.py", "manager/core/settings.py", "manager/core/library.py", "manager/core/service.py",
    "manager/core/sidecar.py", "manager/core/guard.py",
    "manager/http/__init__.py", "manager/http/guard.py", "manager/http/hostcheck.py", "manager/http/common.py", "manager/http/routes.py",
    "tests/run_parallel.py",
    "ui/package.json", "ui/bun.lock", "ui/vite.config.mts", "ui/vitest.config.ts", "ui/tsconfig.json", "ui/tsconfig.node.json", "ui/index.html",
    "ui/components.json", "ui/tests/setup.ts",
}
SHARED_FOLDERS = ("tests/manager/", "ui/scripts/")
# Pack files outside manager/ that are not shared, and the test modules that load them.
ROOT_MODULES = {"agent_nodes.py": ["test_agent_nodes"], "compare.py": ["test_nodes", "test_readme_sync", "test_agent_nodes"],
                "save_image.py": ["test_save_image", "test_character_image", "test_readme_sync", "test_agent_nodes"],
                "image_metadata.py": ["test_save_image", "test_routes", "test_character_node", "test_character_image"],
                "jobs.py": ["test_jobs"], "routes.py": ["test_routes"], "schedulers.py": ["test_schedulers"],
                "anima_connector.py": ["test_anima_expanded"], "anima_expanded.py": ["test_anima_expanded", "test_loaders"], "scripts/update_readme.py": ["test_readme_sync"]}
# Files outside tests/ that Python tests read, and the test or support module that reads them.
READ_BY = {"ui/src/api/": "route_coverage", "web/": "route_coverage", "ui/src/i18n/b2bMessages.ts": "test_manager_archive", "ui/dist/": "test_manager_routes",
           "manager/core/version.py": "test_readme_sync", "skills/": "test_agent_nodes"}


@dataclass
class Plan:
    """What to run. `python` None means every module; `vitest` ["*"] means the whole ui suite."""
    python: set | None = field(default_factory=set)
    js: bool = False
    vitest: list = field(default_factory=list)
    typecheck: bool = False
    dist_check: bool = False
    reasons: list = field(default_factory=list)


def importers(name: str, sources: dict) -> set:
    """Test modules that import module `name`, directly or through support modules; `name` itself when it is a test module."""
    found, todo = {name}, [name]
    while todo:
        current = re.escape(todo.pop())
        pattern = re.compile(rf"^[ \t]*(from[ \t]+{current}[ \t]+import|import[ \t]+{current}\b)", re.M)
        for module, text in sources.items():
            if module not in found and pattern.search(text):
                found.add(module)
                todo.append(module)
    return {module for module in found if module.startswith("test_")}


def manager_imports(path: str, text: str, code: dict) -> set:
    """The manager files that the manager file `path` imports (relative and `manager.` imports, one line each)."""
    folder = path.rsplit("/", 1)[0].split("/")
    found = set()
    for dots, module, names in re.findall(r"^[ \t]*from[ \t]+(\.*)([\w.]*)[ \t]+import[ \t]+\(?([^)\n]*)", text, re.M):
        if dots:
            base = folder[:len(folder) - len(dots) + 1] + (module.split(".") if module else [])
        elif module.startswith("manager"):
            base = module.split(".")
        else:
            continue
        candidates = ["/".join(base) + ".py"] + ["/".join(base + [name.split(" as ")[0].strip()]) + ".py" for name in names.split(",")]
        found |= {candidate for candidate in candidates if candidate in code}
    return found


def manager_tests(path: str, tests: dict, code: dict) -> set:
    """A manager file: test_manager_X*.py and the test modules that import it, for the file itself and every manager file that imports
    it, directly or in a chain. The chain stops at the SHARED hubs, which a change in a single module does not reach."""
    imports = {name: manager_imports(name, text, code) for name, text in code.items()}
    affected, todo = {path}, [path]
    while todo:
        current = todo.pop()
        for name, used in imports.items():
            if current in used and name not in affected and name not in SHARED:
                affected.add(name)
                todo.append(name)
    found, references = set(), []
    for name in affected:
        package, stem = name[:-3].split("/")[-2:]
        found |= {module for module in tests if module.startswith(f"test_manager_{stem.removesuffix('_routes')}")}
        references.append(rf"\bmanager\.{package}\.{stem}\b|^[ \t]*from[ \t]+manager\.{package}[ \t]+import[ \t][^\n]*\b{stem}\b")
    pattern = re.compile("|".join(references), re.M)
    return found | {test for module, text in tests.items() if pattern.search(text) for test in importers(module, tests)}


def select(paths: list, tests: dict, code: dict) -> Plan:
    """The tests for a list of changed paths (relative to the pack, '/' separated). `tests` maps each tests/*.py stem to its text and
    `code` each manager/**/*.py path to its text. Conservative: a shared file, or a file no rule places, gives the full plan."""
    plan, groups, unplaced = Plan(), {}, []
    for path in sorted(set(paths)):
        name = path.rsplit("/", 1)[-1]
        top = path.startswith("tests/") and path.count("/") == 1
        found = set()
        if path in SHARED or path.startswith(SHARED_FOLDERS):
            unplaced.append(path)
            continue
        if path == "README.md":
            found, reason = {"test_readme_sync"}, "README with generated parts"
        elif path.endswith(".md") or path.startswith("docs/") or path == "LICENSE":
            reason = "docs only, no tests"
        elif top and name.endswith(".test.mjs"):
            plan.js, reason = True, "JavaScript test: bun test ./tests/"
        elif top and name.endswith(".py"):
            found, reason = importers(name[:-3], tests), "test module or helper"
        elif re.fullmatch(r"manager/(core|http)/\w+\.py", path):
            found, reason = manager_tests(path, tests, code), "manager code"
        elif path in ROOT_MODULES:
            found, reason = set(ROOT_MODULES[path]), "node code"
        elif path.startswith("web/"):
            plan.js, reason = True, "frontend: bun test ./tests/"
        elif path.startswith("ui/src/"):
            plan.vitest.append(path[3:])
            plan.typecheck = plan.dist_check = True
            kind = "ui styles or text" if path.endswith(".css") or path.startswith("ui/src/i18n/") else "ui code"
            reason = f"{kind}: vitest related, typecheck, ui/dist source-hash check (after 'bun run build' in ui/, commit ui/dist)"
        elif path.startswith("ui/tests/"):
            plan.vitest.append(path[3:])
            plan.typecheck, reason = True, "ui test: vitest, typecheck"
        elif path.startswith(("ui/public/", "ui/dist/")):
            plan.dist_check, reason = True, "ui assets or build: ui/dist source-hash check"
        else:
            unplaced.append(path)
            continue
        if reason in ("test module or helper", "manager code") and not found:
            unplaced.append(path)
            continue
        for prefix, reader in READ_BY.items():
            if path.startswith(prefix):
                found |= importers(reader, tests)
        if found:
            plan.python |= found
            reason += f" -> {', '.join(sorted(found))}"
        groups.setdefault(reason, []).append(path)
    if unplaced:
        return Plan(python=None, js=True, vitest=["*"], typecheck=True, dist_check=True,
                    reasons=[f"full suite (shared file or no rule places it): {', '.join(unplaced)}"])
    plan.reasons = [f"{reason}: {', '.join(files)}" for reason, files in groups.items()]
    if paths:
        plan.python.add(EVERY_CHANGE)
        plan.reasons.append(f"every change -> {EVERY_CHANGE}")
    return plan


def changed_files(base: str) -> list:
    def git(*args):
        return subprocess.run(["git", *args], cwd=PACK, capture_output=True, text=True, encoding="utf-8", check=True).stdout.splitlines()
    return sorted(set(git("diff", "--name-only", f"{base}...HEAD") + git("diff", "--name-only", "HEAD") + git("ls-files", "--others", "--exclude-standard")))


def sources() -> tuple[dict, dict]:
    """The texts `select` reads: tests/*.py by stem and manager/**/*.py by path."""
    tests = {path.stem: path.read_text(encoding="utf-8") for path in TESTS.glob("*.py")}
    code = {path.relative_to(PACK).as_posix(): path.read_text(encoding="utf-8") for path in (PACK / "manager").rglob("*.py")}
    return tests, code


def commands(plan: Plan) -> list:
    """The steps of a plan besides the Python modules, as (label, folder, command)."""
    bun = shutil.which("bun") or "bun"
    steps = []
    if plan.js:
        steps.append(("JavaScript tests", PACK, [bun, "test", "./tests/"]))
    if plan.vitest == ["*"]:
        steps.append(("ui tests", UI, [bun, "--bun", "vitest", "run"]))
    elif plan.vitest:
        steps.append(("ui tests (related)", UI, [bun, "--bun", "vitest", "related", "--run", "--passWithNoTests", *plan.vitest]))
    if plan.typecheck:
        steps.append(("ui typecheck", UI, [bun, "run", "typecheck"]))
    if plan.dist_check:
        steps.append(("ui/dist source-hash check", UI, [bun, "scripts/source-hash.cjs", "check"]))
    return steps


def run(module: str) -> tuple[str, float, int, str]:
    scratch = tempfile.mkdtemp(prefix="moobox_test_")
    env = {**os.environ, "TEMP": scratch, "TMP": scratch, "TMPDIR": scratch}
    start = time.perf_counter()
    try:
        done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", str(TESTS), "-p", f"{module}.py"], cwd=PACK, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return module, time.perf_counter() - start, done.returncode, done.stdout + done.stderr


def run_python(names: list, jobs: int) -> bool:
    sizes = {name: (TESTS / f"{name}.py").stat().st_size for name in names}
    load = sorted(name for name in names if name.endswith("_load"))
    together = sorted((name for name in names if name not in load), key=lambda name: -sizes[name])
    start = time.perf_counter()
    with ThreadPoolExecutor(jobs) as pool:
        results = list(pool.map(run, together))
    retried = []
    for name in load:
        result = run(name)
        if result[2]:
            retried.append(name)
            result = run(name)
        results.append(result)
    failed = [result for result in results if result[2]]
    for module, seconds, code, output in sorted(results, key=lambda result: -result[1])[:8]:
        print(f"{seconds:7.1f}s  {module}")
    for module, seconds, code, output in failed:
        print(f"\n===== {module} failed =====\n{output.rstrip()}")
    if retried:
        print(f"\nload lane, run a second time after a failure: {', '.join(retried)}")
    ran = sum(int(match.group(1)) for *_, output in results if (match := re.search(r"Ran (\d+) test", output)))
    print(f"\n{len(results)} modules, {ran} tests, {len(failed)} modules failed, {time.perf_counter() - start:.0f}s")
    return not failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    cpus = os.cpu_count() or 2
    default_jobs = min(8, cpus) if os.environ.get("CI") else max(2, cpus // 2)
    parser.add_argument("-j", type=int, default=default_jobs, help="processes at a time (default: half the CPUs, all up to 8 when CI is set)")
    parser.add_argument("--smoke", action="store_true", help="only the fast smoke modules")
    parser.add_argument("--changed", nargs="?", const="master", metavar="BASE", help="only the tests for the files changed since BASE (default master)")
    parser.add_argument("--dry-run", action="store_true", help="print the plan without running it")
    parser.add_argument("modules", nargs="*", help="module names without .py (default: all test_*.py)")
    args = parser.parse_args()
    every = sorted(path.stem for path in TESTS.glob("test_*.py"))
    steps = []
    if args.changed:
        plan = select(changed_files(args.changed), *sources())
        for reason in plan.reasons or ["no changed files: nothing to run"]:
            print(f"- {reason}")
        names = every if plan.python is None else sorted(plan.python)
        steps = commands(plan)
    else:
        names = args.modules or (SMOKE if args.smoke else every)
    if args.dry_run:
        print(f"python, {len(names)} modules: {' '.join(names) or '-'}")
        for label, folder, command in steps:
            print(f"{label} (in {'ui/' if folder == UI else './'}): {' '.join(['bun', *command[1:]])}")
        return 0
    passed = run_python(names, args.j) if names else True
    for label, folder, command in steps:
        print(f"\n===== {label} =====", flush=True)
        passed = subprocess.run(command, cwd=folder).returncode == 0 and passed
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
