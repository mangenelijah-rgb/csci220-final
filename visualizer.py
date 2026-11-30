import array
import os
import sys
import traceback
from pathlib import Path

# Ensure Pygame does not silently fall back to a headless dummy driver
if os.environ.get("SDL_VIDEODRIVER") == "dummy":
    del os.environ["SDL_VIDEODRIVER"]

import pygame
from c_package.c_maze import BitMaze, SolverResult

PROJECT_ROOT = Path(__file__).resolve().parent
RUNS_DIR = PROJECT_ROOT / "runs"

# Color Palette (RGB)
BG_COLOR = (25, 25, 30)
WALL_COLOR = (40, 42, 54)
PATH_OPEN_COLOR = (240, 240, 245)
VISITED_OFF_PATH = (220, 50, 50)     # Red: Searched, not on final solution
VISITED_ON_PATH = (50, 205, 50)      # Green: Searched, on final solution
CURRENT_POS_COLOR = (30, 144, 255)   # Blue: Current active search head
START_COLOR = (255, 215, 0)          # Gold: Start cell
END_COLOR = (180, 50, 220)           # Purple: End cell
TEXT_COLOR = (255, 255, 255)
SLIDER_TRACK_COLOR = (65, 68, 82)
SLIDER_FILL_COLOR = (30, 144, 255)
SLIDER_KNOB_COLOR = (255, 255, 255)


def resolve_run_dir() -> Path:
    """Uses CLI argument if provided, otherwise falls back to runs/latest.txt."""
    if len(sys.argv) > 1:
        p = Path(sys.argv[1]).resolve()
        if not p.exists():
            raise FileNotFoundError(f"Specified run directory does not exist: {p}")
        return p

    latest_ptr = RUNS_DIR / "latest.txt"
    if latest_ptr.exists():
        raw_path = latest_ptr.read_text().strip()
        p = Path(raw_path)
        if not p.is_absolute():
            p = (PROJECT_ROOT / p).resolve()
        if not p.exists():
            raise FileNotFoundError(f"Path inside runs/latest.txt does not exist: {p}")
        return p

    raise FileNotFoundError("No run directory specified and runs/latest.txt not found. Run main.py first.")


def discover_results(results_dir: Path) -> list[SolverResult]:
    """Finds and loads all *_meta.json files in the run's results directory."""
    if not results_dir.exists():
        raise FileNotFoundError(f"Results folder not found: {results_dir}. Run Benchmark.py first.")

    meta_files = sorted(results_dir.rglob("*_meta.json"))
    if not meta_files:
        raise FileNotFoundError(f"No *_meta.json files found in {results_dir}. Run Benchmark.py first.")

    return [SolverResult.load_from_json(mf) for mf in meta_files]


def load_packed_history(res: SolverResult) -> tuple[array.array, array.array]:
    """Loads searched coordinates into compact integer arrays for fast scrubbing."""
    xs = array.array("I")
    ys = array.array("I")
    for x, y in res.iter_searched():
        xs.append(x)
        ys.append(y)
    return xs, ys

def run_visualizer(maze: BitMaze, solver_results: list[SolverResult]):
    pygame.init()
    pygame.display.init()

    driver = pygame.display.get_driver()
    print(f"Pygame initialized using video driver: {driver}")

    # Layout dimensions
    top_hud_height = 64
    bottom_bar_height = 56
    max_board_w, max_board_h = 1200, 780
    cell_size = max(1, min(max_board_w // maze.width, max_board_h // maze.height))

    win_w = max(820, maze.width * cell_size)
    win_h = maze.height * cell_size + top_hud_height + bottom_bar_height

    screen = pygame.display.set_mode((win_w, win_h))
    pygame.display.set_caption("Maze Algorithm Visualizer")
    pygame.event.pump()

    font = pygame.font.SysFont("consolas", 16, bold=True)
    small_font = pygame.font.SysFont("consolas", 13, bold=True)
    marker_font = pygame.font.SysFont("consolas", max(10, min(20, cell_size)), bold=True)
    clock = pygame.time.Clock()

    # Pre-render the base maze surface
    base_maze_surf = pygame.Surface((maze.width * cell_size, maze.height * cell_size))
    for y in range(maze.height):
        for x in range(maze.width):
            color = WALL_COLOR if maze[y][x] == 1 else PATH_OPEN_COLOR
            pygame.draw.rect(
                base_maze_surf, color, (x * cell_size, y * cell_size, cell_size, cell_size)
            )

    # Dynamic blue cursor size
    cursor_size = max(18, int(cell_size * 1.8))
    marker_size = max(22, int(cell_size * 2.0))

    history_cache: dict[int, tuple[array.array, array.array]] = {}

    algo_idx = 0
    steps_per_frame = max(1, (maze.width * maze.height) // 500)
    paused = False
    dragging_slider = False

    # Slider geometry
    slider_margin_x = 30
    slider_w = win_w - (slider_margin_x * 2)
    slider_h = 10
    slider_y = top_hud_height + (maze.height * cell_size) + 14
    slider_rect = pygame.Rect(slider_margin_x, slider_y, slider_w, slider_h)

    def get_algo_data(index: int):
        res = solver_results[index]
        if index not in history_cache:
            history_cache[index] = load_packed_history(res)
        xs, ys = history_cache[index]
        board = base_maze_surf.copy()
        return res, xs, ys, board, 0, 0

    curr_res, hist_x, hist_y, board_surf, target_step, rendered_step = get_algo_data(algo_idx)
    total_steps = len(hist_x)

    def sync_board_to_step(target: int):
        nonlocal board_surf, rendered_step
        target = max(0, min(total_steps, target))

        if target < rendered_step:
            board_surf = base_maze_surf.copy()
            rendered_step = 0

        stamp_limit = max(0, target - 1)
        for i in range(rendered_step, stamp_limit):
            px, py = hist_x[i], hist_y[i]
            perm_color = VISITED_ON_PATH if curr_res.is_on_path(px, py) else VISITED_OFF_PATH
            pygame.draw.rect(
                board_surf, perm_color, (px * cell_size, py * cell_size, cell_size, cell_size)
            )

        if target == total_steps and total_steps > 0 and rendered_step < total_steps:
            px, py = hist_x[total_steps - 1], hist_y[total_steps - 1]
            perm_color = VISITED_ON_PATH if curr_res.is_on_path(px, py) else VISITED_OFF_PATH
            pygame.draw.rect(
                board_surf, perm_color, (px * cell_size, py * cell_size, cell_size, cell_size)
            )

        rendered_step = stamp_limit if target < total_steps else total_steps

    def scrub_from_mouse(mouse_x: int):
        nonlocal target_step, paused
        if total_steps == 0:
            return
        ratio = max(0.0, min(1.0, (mouse_x - slider_rect.x) / slider_rect.width))
        target_step = int(round(ratio * total_steps))
        paused = True

    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False

            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                hit_rect = slider_rect.inflate(16, 24)
                if hit_rect.collidepoint(event.pos):
                    dragging_slider = True
                    scrub_from_mouse(event.pos[0])

            elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                dragging_slider = False

            elif event.type == pygame.MOUSEMOTION and dragging_slider:
                scrub_from_mouse(event.pos[0])

            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    running = False
                elif event.key == pygame.K_SPACE:
                    if target_step >= total_steps:
                        target_step = 0
                    paused = not paused
                elif event.key == pygame.K_r:
                    target_step = 0
                    paused = False
                elif event.key == pygame.K_RIGHT:
                    algo_idx = (algo_idx + 1) % len(solver_results)
                    curr_res, hist_x, hist_y, board_surf, target_step, rendered_step = get_algo_data(algo_idx)
                    total_steps = len(hist_x)
                elif event.key == pygame.K_LEFT:
                    algo_idx = (algo_idx - 1) % len(solver_results)
                    curr_res, hist_x, hist_y, board_surf, target_step, rendered_step = get_algo_data(algo_idx)
                    total_steps = len(hist_x)
                elif event.key == pygame.K_UP:
                    steps_per_frame = min(5000, steps_per_frame * 2)
                elif event.key == pygame.K_DOWN:
                    steps_per_frame = max(1, steps_per_frame // 2)
                elif event.key == pygame.K_PERIOD:
                    paused = True
                    target_step = min(total_steps, target_step + 1)
                elif event.key == pygame.K_COMMA:
                    paused = True
                    target_step = max(0, target_step - 1)

        if not paused and not dragging_slider and target_step < total_steps:
            target_step = min(total_steps, target_step + steps_per_frame)

        sync_board_to_step(target_step)

        # --- Rendering ---
        screen.fill(BG_COLOR)
        board_x_offset = (win_w - board_surf.get_width()) // 2
        screen.blit(board_surf, (board_x_offset, top_hud_height))

        # Draw Start (S) and End (E) markers
        sx, sy = maze.start
        ex, ey = maze.end

        start_rect = pygame.Rect(
            board_x_offset + sx * cell_size + (cell_size - marker_size) // 2,
            top_hud_height + sy * cell_size + (cell_size - marker_size) // 2,
            marker_size,
            marker_size,
        )
        end_rect = pygame.Rect(
            board_x_offset + ex * cell_size + (cell_size - marker_size) // 2,
            top_hud_height + ey * cell_size + (cell_size - marker_size) // 2,
            marker_size,
            marker_size,
        )

        pygame.draw.rect(screen, START_COLOR, start_rect)
        pygame.draw.rect(screen, (0, 0, 0), start_rect, 1)
        pygame.draw.rect(screen, END_COLOR, end_rect)
        pygame.draw.rect(screen, (255, 255, 255), end_rect, 1)

        if cell_size >= 10:
            s_lbl = marker_font.render("S", True, (0, 0, 0))
            e_lbl = marker_font.render("E", True, (255, 255, 255))
            screen.blit(s_lbl, s_lbl.get_rect(center=start_rect.center))
            screen.blit(e_lbl, e_lbl.get_rect(center=end_rect.center))

        # Draw dynamically scaled Blue cursor at current search head
        if 0 < target_step <= total_steps:
            cx, cy = hist_x[target_step - 1], hist_y[target_step - 1]
            center_x = board_x_offset + cx * cell_size + cell_size // 2
            center_y = top_hud_height + cy * cell_size + cell_size // 2
            cursor_rect = pygame.Rect(0, 0, cursor_size, cursor_size)
            cursor_rect.center = (center_x, center_y)

            pygame.draw.rect(screen, CURRENT_POS_COLOR, cursor_rect)
            pygame.draw.rect(screen, (255, 255, 255), cursor_rect, 1)

        # Draw Bottom Timeline Slider
        pygame.draw.rect(screen, SLIDER_TRACK_COLOR, slider_rect, border_radius=5)
        progress = (target_step / total_steps) if total_steps > 0 else 0.0
        fill_w = int(slider_rect.width * progress)
        if fill_w > 0:
            fill_rect = pygame.Rect(slider_rect.x, slider_rect.y, fill_w, slider_rect.height)
            pygame.draw.rect(screen, SLIDER_FILL_COLOR, fill_rect, border_radius=5)

        knob_x = slider_rect.x + fill_w
        knob_y = slider_rect.centery
        pygame.draw.circle(screen, SLIDER_KNOB_COLOR, (knob_x, knob_y), 9)
        pygame.draw.circle(screen, CURRENT_POS_COLOR, (knob_x, knob_y), 5)

        pct_text = small_font.render(f"Timeline: {progress * 100:5.1f}%  (Drag bar or , / .)", True, (180, 180, 190))
        legend_text = small_font.render("S=Start  E=End  Blue=Current  Green=Solution  Red=Explored", True, (180, 180, 190))
        screen.blit(pct_text, (slider_rect.x, slider_rect.bottom + 8))
        screen.blit(legend_text, (win_w - legend_text.get_width() - slider_margin_x, slider_rect.bottom + 8))

        # Render Top HUD text
        finished = target_step >= total_steps
        status = "DONE" if finished else ("PAUSED" if paused else f"{steps_per_frame}x speed")
        line1 = f"[{algo_idx + 1}/{len(solver_results)}] {curr_res.algorithm} | Searched: {target_step}/{total_steps} | Final Steps: {curr_res.steps}"
        line2 = f"Status: {status}   |   [Left/Right] Switch Algo  [Up/Down] Speed  [Space] Play/Pause  [R] Reset"

        screen.blit(font.render(line1, True, TEXT_COLOR), (15, 10))
        screen.blit(font.render(line2, True, (180, 180, 190)), (15, 36))

        pygame.display.flip()
        clock.tick(60)

    pygame.quit()


if __name__ == "__main__":
    try:
        run_dir = resolve_run_dir()
        print(f"Loading run from: {run_dir}")
        maze = BitMaze.from_json(run_dir / "maze.json")
        results = discover_results(run_dir / "results")
        print(f"Loaded {len(results)} solver results ({maze.width}x{maze.height} maze). Starting GUI...")
        run_visualizer(maze, results)
    except Exception:
        traceback.print_exc()
        sys.exit(1)