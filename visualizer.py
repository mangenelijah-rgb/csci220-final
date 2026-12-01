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

    # HUD stays fixed; the maze board scales into whatever is left.
    top_hud_height = 64
    bottom_bar_height = 56

    desktop_sizes = pygame.display.get_desktop_sizes()
    if desktop_sizes:
        desktop_w, desktop_h = desktop_sizes[0]
    else:
        info = pygame.display.Info()
        desktop_w = info.current_w or 1280
        desktop_h = info.current_h or 800

    # Leave room for the title bar and taskbar, and never open larger than the screen.
    max_w = min(desktop_w, max(320, desktop_w - 48))
    max_h = min(desktop_h, max(240, desktop_h - 96))
    board_max_h = max(1, max_h - top_hud_height - bottom_bar_height)
    ideal_cell = 22
    cell = min(ideal_cell, max_w / maze.width, board_max_h / maze.height)
    win_w = min(max_w, max(min(640, max_w), int(maze.width * cell)))
    win_h = min(max_h, max(min(480, max_h), int(maze.height * cell) + top_hud_height + bottom_bar_height))

    screen = pygame.display.set_mode((win_w, win_h), pygame.RESIZABLE)
    pygame.display.set_caption("Maze Algorithm Visualizer")
    pygame.event.pump()

    font = pygame.font.SysFont("consolas", 16, bold=True)
    small_font = pygame.font.SysFont("consolas", 13, bold=True)
    clock = pygame.time.Clock()

    # One pixel per cell. The board is scaled to the window at draw time,
    # so large mazes shrink to fit and the window can be dragged to any size.
    base_maze_surf = pygame.Surface((maze.width, maze.height))
    pixels = pygame.PixelArray(base_maze_surf)
    try:
        wall_px = base_maze_surf.map_rgb(WALL_COLOR)
        open_px = base_maze_surf.map_rgb(PATH_OPEN_COLOR)
        for y in range(maze.height):
            row = maze[y]
            for x in range(maze.width):
                pixels[x, y] = wall_px if row[x] == 1 else open_px
    finally:
        pixels.close()

    board_dest = pygame.Rect(0, 0, 1, 1)
    slider_rect = pygame.Rect(0, 0, 1, 1)
    scale_x = 1.0
    scale_y = 1.0
    slider_margin_x = 30

    def apply_layout(width: int, height: int):
        nonlocal win_w, win_h, board_dest, slider_rect, scale_x, scale_y
        win_w = max(1, width)
        win_h = max(1, height)
        avail_h = max(1, win_h - top_hud_height - bottom_bar_height)
        fit = min(win_w / maze.width, avail_h / maze.height)
        disp_w = max(1, min(win_w, int(maze.width * fit)))
        disp_h = max(1, min(avail_h, int(maze.height * fit)))
        board_dest = pygame.Rect(
            (win_w - disp_w) // 2,
            top_hud_height + (avail_h - disp_h) // 2,
            disp_w,
            disp_h,
        )
        scale_x = disp_w / maze.width
        scale_y = disp_h / maze.height
        slider_w = max(10, win_w - slider_margin_x * 2)
        slider_y = min(win_h - 14, win_h - bottom_bar_height + 12)
        slider_rect.update(slider_margin_x, max(0, slider_y), slider_w, 10)

    def cell_center(cell_x: int, cell_y: int) -> tuple[int, int]:
        return (
            int(board_dest.x + (cell_x + 0.5) * scale_x),
            int(board_dest.y + (cell_y + 0.5) * scale_y),
        )

    apply_layout(win_w, win_h)

    history_cache: dict[int, tuple[array.array, array.array]] = {}

    algo_idx = 0
    steps_per_frame = max(1, (maze.width * maze.height) // 500)
    paused = False
    dragging_slider = False
    marker_label_px = 0
    marker_font = font
    start_label = font.render("S", True, (0, 0, 0))
    end_label = font.render("E", True, (255, 255, 255))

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
        paint_last = target == total_steps and total_steps > 0 and rendered_step < total_steps
        if stamp_limit > rendered_step or paint_last:
            visited = pygame.PixelArray(board_surf)
            try:
                on_px = board_surf.map_rgb(VISITED_ON_PATH)
                off_px = board_surf.map_rgb(VISITED_OFF_PATH)
                for i in range(rendered_step, stamp_limit):
                    px, py = hist_x[i], hist_y[i]
                    visited[px, py] = on_px if curr_res.is_on_path(px, py) else off_px
                if paint_last:
                    px, py = hist_x[total_steps - 1], hist_y[total_steps - 1]
                    visited[px, py] = on_px if curr_res.is_on_path(px, py) else off_px
            finally:
                visited.close()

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

            elif event.type == pygame.VIDEORESIZE:
                resize = getattr(event, "size", (event.w, event.h))
                apply_layout(resize[0], resize[1])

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

        # Window size can change from the resize event or the window manager.
        current_w, current_h = screen.get_size()
        if current_w != win_w or current_h != win_h:
            apply_layout(current_w, current_h)

        cell_px = min(scale_x, scale_y)
        marker_size = max(8, min(28, int(cell_px * 2.0)))
        cursor_size = max(6, min(24, int(cell_px * 1.8)))

        # --- Rendering ---
        screen.fill(BG_COLOR)
        scaled_board = pygame.transform.scale(board_surf, board_dest.size)
        screen.blit(scaled_board, board_dest.topleft)

        # Draw Start (S) and End (E) markers
        sx, sy = maze.start
        ex, ey = maze.end

        start_rect = pygame.Rect(0, 0, marker_size, marker_size)
        end_rect = pygame.Rect(0, 0, marker_size, marker_size)
        start_rect.center = cell_center(sx, sy)
        end_rect.center = cell_center(ex, ey)

        pygame.draw.rect(screen, START_COLOR, start_rect)
        pygame.draw.rect(screen, (0, 0, 0), start_rect, 1)
        pygame.draw.rect(screen, END_COLOR, end_rect)
        pygame.draw.rect(screen, (255, 255, 255), end_rect, 1)

        if cell_px >= 10 and marker_size >= 12:
            label_px = max(10, min(20, marker_size - 4))
            if label_px != marker_label_px:
                marker_label_px = label_px
                marker_font = pygame.font.SysFont("consolas", label_px, bold=True)
                start_label = marker_font.render("S", True, (0, 0, 0))
                end_label = marker_font.render("E", True, (255, 255, 255))
            screen.blit(start_label, start_label.get_rect(center=start_rect.center))
            screen.blit(end_label, end_label.get_rect(center=end_rect.center))

        # Draw dynamically scaled Blue cursor at current search head
        if 0 < target_step <= total_steps:
            cx, cy = hist_x[target_step - 1], hist_y[target_step - 1]
            cursor_rect = pygame.Rect(0, 0, cursor_size, cursor_size)
            cursor_rect.center = cell_center(cx, cy)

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
        legend_x = win_w - legend_text.get_width() - slider_margin_x
        if legend_x > slider_rect.x + pct_text.get_width() + 12:
            screen.blit(legend_text, (legend_x, slider_rect.bottom + 8))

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