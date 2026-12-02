import importlib.util
import json
import signal
import subprocess
import sys
import time
from pathlib import Path
from c_package.c_maze import BitMaze, SolverResult

PROJECT_ROOT = Path(__file__).resolve().parent
SOLVERS_DIR = PROJECT_ROOT / "Solvers"
RUNS_DIR = PROJECT_ROOT / "runs"
CHUNK_SIZE = 50_000


def resolve_run_dir() -> Path:
    """Uses the CLI argument if provided, otherwise falls back to runs/latest.txt."""
    if len(sys.argv) > 1:
        return Path(sys.argv[1]).resolve()

    latest_ptr = RUNS_DIR / "latest.txt"
    if latest_ptr.exists():
        return Path(latest_ptr.read_text().strip())

    print("Error: No run directory specified and runs/latest.txt not found. Run main.py first.")
    sys.exit(1)


def load_solver_module(filename: str):
    file_path = SOLVERS_DIR / filename
    if not file_path.exists():
        raise FileNotFoundError(f"Could not find {file_path}")
    spec = importlib.util.spec_from_file_location(filename[:-3], file_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def print_solved_maze(maze: BitMaze, result: SolverResult):
    symbols = {0: "  ", 1: "##", 2: "S ", 3: "E "}
    for y, row in enumerate(maze):
        line = []
        for x, cell in enumerate(row):
            if result.is_on_path(x, y) and cell == 0:
                line.append("• ")
            else:
                line.append(symbols[cell])
        print("".join(line))


if __name__ == "__main__":
    run_dir = resolve_run_dir()
    maze_file = run_dir / "maze.json"
    results_dir = run_dir / "results"

    if not maze_file.exists():
        print(f"Error: {maze_file} not found.")
        sys.exit(1)

    with open(maze_file, "r") as f:
        maze_meta = json.load(f)
    maze_w = maze_meta["w"]
    maze_h = maze_meta["h"]

    solvers = [
        ("Breadth-First Search (BFS)",      "Breadth-first-search.py",           "solve_bfs",        "bfs"),
        ("Depth-First Search (DFS)",        "Depth-first-search.py",             "solve_dfs",        "dfs"),
        ("Left-Wall Follower",              "Left-wall-follow.py",               "solve_left_wall",  "left_wall"),
        ("Right-Wall Follower",             "Right-wall-follow.py",              "solve_right_wall", "right_wall"),
        ("Lobotomized Fruit Fly (Shadow)",  "Labotomized-fruit-fly-Shadow.py", "solve_fruitfly",   "fruitfly"),
    ]

    SOLVER_RUN_CODE = r'''
import importlib.util
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from c_package.c_maze import BitMaze

project_root = Path(sys.argv[1])
run_dir = Path(sys.argv[2])
filename = sys.argv[3]
func_name = sys.argv[4]
subdir = sys.argv[5]
chunk_size = int(sys.argv[6])

maze = BitMaze.from_json(run_dir / "maze.json")

spec = importlib.util.spec_from_file_location(filename[:-3], project_root / "Solvers" / filename)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
solve_fn = getattr(module, func_name)

solver_out_dir = run_dir / "results" / subdir

start_time = time.perf_counter()
res = solve_fn(maze, output_dir=solver_out_dir, chunk_size=chunk_size)
elapsed_ms = (time.perf_counter() - start_time) * 1000

summary = {
    "steps": res.steps,
    "operations": res.operations,
    "searched_count": res.searched_count,
    "chunks": len(res._chunk_files),
    "time_ms": elapsed_ms,
    "ok": True,
}
print(json.dumps(summary))
sys.exit(0)
'''

    results = []
    print(f"Run directory: {run_dir}")
    print(f"Running {len(solvers)} solvers on {maze_w}x{maze_h} maze...\n")

    for idx, (label, filename, func_name, subdir) in enumerate(solvers, start=1):
        try:
            proc = subprocess.run(
                [
                    sys.executable, "-c", SOLVER_RUN_CODE,
                    str(PROJECT_ROOT), str(run_dir), filename, func_name, subdir, str(CHUNK_SIZE),
                ],
                capture_output=True,
                text=True,
            )

            if proc.returncode == 0:
                summary = json.loads(proc.stdout.strip().splitlines()[-1])
                steps = summary["steps"] if summary["steps"] > 0 else float("inf")
                results.append({
                    "name": label,
                    "steps": steps,
                    "operations": summary["operations"],
                    "searched": summary["searched_count"],
                    "chunks": summary["chunks"],
                    "time_ms": summary["time_ms"],
                })
                print("=" * 65)
                print(f"{idx}. {label}")
                print("=" * 65)
                print(
                    f"\nSteps: {steps} | Operations: {summary['operations']} | "
                    f"Searched: {summary['searched_count']} ({summary['chunks']} JSON chunks) | "
                    f"Time: {summary['time_ms']:.3f} ms\n"
                )
            elif proc.returncode < 0:
                signum = -proc.returncode
                try:
                    sig_name = signal.Signals(signum).name
                except (ValueError, AttributeError):
                    sig_name = str(signum)
                print(
                    f"[Memory] {label} terminated (signal {sig_name}, likely out of memory). "
                    f"Skipping to protect the host process.\n"
                )
                results.append({
                    "name": label,
                    "steps": float("inf"),
                    "operations": 0,
                    "searched": 0,
                    "chunks": "OOM",
                    "time_ms": 0.0,
                })
            else:
                print(
                    f"[Error] {label} failed (exit {proc.returncode}): "
                    f"{proc.stderr.strip()}\n"
                )

        except Exception as e:
            print(f"[Warning] Skipped {label}: {e}\n")

    results.sort(key=lambda r: (r["steps"], r["operations"]))

    print("=" * 86)
    print(f"FINAL RANKED LEADERBOARD ({maze_w}x{maze_h} Maze)")
    print("=" * 86)
    header = (
        f"{'Rank':<6} {'Algorithm':<32} {'Steps':<10} "
        f"{'Operations':<14} {'Searched':<12} {'Chunks':<8} {'Time (ms)':<10}"
    )
    print(header)
    print("-" * len(header))

    for rank, r in enumerate(results, start=1):
        print(
            f"#{rank:<5} {r['name']:<32} {r['steps']:<10} "
            f"{r['operations']:<14} {r['searched']:<12} {r['chunks']:<8} {r['time_ms']:.3f}"
        )