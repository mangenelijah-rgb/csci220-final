import json
import random
import sys
from array import array
from pathlib import Path
from c_package.c_maze import BitMaze, SolverResult

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MAZE_FILE = PROJECT_ROOT / "maze.json"

# Direction vectors: 0=North, 1=East, 2=South, 3=West
DIRS = ((0, -1), (1, 0), (0, 1), (-1, 0))
# Separate X/Y components for faster access (avoids tuple indexing)
DIRS_X = (0, 1, 0, -1)
DIRS_Y = (-1, 0, 1, 0)

# --- Neural Circuit Parameters (Drosophila-inspired Central Complex model) ---
SEED = 42                    # Fixed RNG seed for reproducibility
W_SENSOR_EPG = 1.45          # Sensory input weight to EPG (compass) neurons
W_GOAL_EPG = 0.45            # Goal gradient weight to EPG neurons
W_EPG_PFL3 = 1.20            # EPG to PFL3 (steering) weight
W_LAT = -0.65                # Lateral inhibition (GABAergic, winner-take-all)
W_PFL3_DN = 1.40             # PFL3 to descending motor neuron weight
W_MEM_INHIB = -1.10          # Memory/aversive habituation weight
TAU = 0.82                   # Membrane leak factor (LIF time constant)
V_THRESH = 1.0               # Firing threshold for spiking neurons
TICKS = 12                   # Number of simulation ticks per decision
NOISE = 0.08                 # Neural noise range (+/-) for stochasticity
TIE_BREAK = 0.05             # Random tie-breaker for final decision
VISIT_WEIGHT = 2.5           # Penalty multiplier for revisiting cells
DEAD_END_THRESH = 1          # Threshold for marking dead ends (<= 1 open exit)

# Global RNG instance (seeded for deterministic behavior)
rng = random.Random(SEED)
rand_uniform = rng.uniform  # Bound locally for speed


def get_initial_facing(sx: int, sy: int, width: int, height: int) -> int:
    """
    Determine initial facing direction based on which outer wall the start is on.
    The agent starts facing INTO the maze from the entrance.
    """
    if sy == 0:
        return 2  # Top wall -> face South
    if sx == width - 1:
        return 3  # Right wall -> face West
    if sy == height - 1:
        return 0  # Bottom wall -> face North
    return 1      # Left wall -> face East


def decide_turn_inline(
    o0: bool, o1: bool, o2: bool,
    g0: float, g1: float, g2: float,
    p0: float, p1: float, p2: float,
) -> tuple[int, int]:
    """
    Inline spiking neural network decision function.
    
    Simulates a 3-layer Leaky Integrate-and-Fire (LIF) network inspired by
    Drosophila Central Complex (CX) navigation circuitry:
    
    Layer 1 (EPG - Ellipsoid Body Compass Neurons):
      - Encodes heading direction and goal gradient
      - Receives sensory input (open corridors) + goal bias + memory penalty
      - 3 units corresponding to Left, Forward, Right relative directions
    
    Layer 2 (PFL3 - Fan-shaped Body Steering Neurons):
      - Compares EPG activity across directions
      - Implements winner-take-all via lateral inhibition (W_LAT)
      - Outputs steering command strength
    
    Layer 3 (DNa01/DNa02 - Descending Motor Neurons):
      - Integrates PFL3 output over time
      - Spike count determines turn preference
    
    Returns: (turn_direction, neural_operations_count)
      turn_direction: -1=left, 0=straight, 1=right, 2=U-turn
    """
    open_count = o0 + o1 + o2

    # Dead end or all forward paths sealed: immediate 180-degree U-turn
    if open_count == 0:
        return 2, TICKS * 9

    # Forced 1-way hallway or bend: only 1 EPG sector receives input
    if open_count == 1:
        if o0:
            return -1, TICKS * 9
        return (0 if o1 else 1), TICKS * 9

    # Junction (2 or 3 open paths): run unrolled LIF spiking competition
    # Compute base input currents for each EPG unit
    base0 = (W_SENSOR_EPG + W_GOAL_EPG * g0 + W_MEM_INHIB * p0) if o0 else 0.0
    base1 = (W_SENSOR_EPG + W_GOAL_EPG * g1 + W_MEM_INHIB * p1) if o1 else 0.0
    base2 = (W_SENSOR_EPG + W_GOAL_EPG * g2 + W_MEM_INHIB * p2) if o2 else 0.0

    # Membrane potentials for 3 layers x 3 directions
    ve0 = ve1 = ve2 = 0.0  # EPG layer
    vp0 = vp1 = vp2 = 0.0  # PFL3 layer
    vd0 = vd1 = vd2 = 0.0  # DN layer
    s0 = s1 = s2 = 0       # Spike counters for DN layer

    # Unrolled simulation loop (12 ticks per decision)
    for _ in range(TICKS):
        # --- EPG Layer: Leaky Integrate-and-Fire ---
        es0 = es1 = es2 = 0  # EPG spike outputs
        if o0:
            ve0 = TAU * ve0 + base0 + rand_uniform(-NOISE, NOISE)
            if ve0 >= V_THRESH:
                es0 = 1
                ve0 = 0.0
        if o1:
            ve1 = TAU * ve1 + base1 + rand_uniform(-NOISE, NOISE)
            if ve1 >= V_THRESH:
                es1 = 1
                ve1 = 0.0
        if o2:
            ve2 = TAU * ve2 + base2 + rand_uniform(-NOISE, NOISE)
            if ve2 >= V_THRESH:
                es2 = 1
                ve2 = 0.0

        # --- PFL3 Layer: Steering with Lateral Inhibition ---
        ps0 = ps1 = ps2 = 0  # PFL3 spike outputs
        # Each PFL3 unit gets excitatory input from corresponding EPG
        # and inhibitory input from the other two EPG units (winner-take-all)
        vp0 = TAU * vp0 + W_EPG_PFL3 * es0 + W_LAT * (es1 + es2)
        if vp0 >= V_THRESH:
            ps0 = 1
            vp0 = 0.0

        vp1 = TAU * vp1 + W_EPG_PFL3 * es1 + W_LAT * (es0 + es2)
        if vp1 >= V_THRESH:
            ps1 = 1
            vp1 = 0.0

        vp2 = TAU * vp2 + W_EPG_PFL3 * es2 + W_LAT * (es0 + es1)
        if vp2 >= V_THRESH:
            ps2 = 1
            vp2 = 0.0

        # --- DN Layer: Motor Command Integration ---
        vd0 = TAU * vd0 + W_PFL3_DN * ps0
        if vd0 >= V_THRESH:
            s0 += 1
            vd0 = 0.0

        vd1 = TAU * vd1 + W_PFL3_DN * ps1
        if vd1 >= V_THRESH:
            s1 += 1
            vd1 = 0.0

        vd2 = TAU * vd2 + W_PFL3_DN * ps2
        if vd2 >= V_THRESH:
            s2 += 1
            vd2 = 0.0

    # Final decision: pick direction with highest spike count + residual potential
    best_turn = 0
    best_score = -1e9
    if o0:
        sc = s0 + vd0 + rand_uniform(0.0, TIE_BREAK)
        if sc > best_score:
            best_score = sc
            best_turn = -1
    if o1:
        sc = s1 + vd1 + rand_uniform(0.0, TIE_BREAK)
        if sc > best_score:
            best_score = sc
            best_turn = 0
    if o2:
        sc = s2 + vd2 + rand_uniform(0.0, TIE_BREAK)
        if sc > best_score:
            best_score = sc
            best_turn = 1

    return best_turn, TICKS * 9


def solve_fruitfly(
    maze: BitMaze,
    output_dir: str | Path = PROJECT_ROOT / "results",
    chunk_size: int = 50_000,
) -> SolverResult:
    """
    Lobotomized Fruit Fly (Shadow) solver.
    
    Bio-inspired navigation using a spiking neural network model of the
    Drosophila Central Complex (CX). The agent makes local decisions at each
    junction based on:
    
    1. Sensory input: Which directions are open (not walls)
    2. Goal gradient: Euclidean distance change toward the end (squared distance)
    3. Memory/habituation: Penalty for revisiting cells (prevents loops)
    4. Dead-end detection: Marks cells with <=1 open exit to avoid re-entry
    
    The neural circuit runs a 12-tick LIF simulation at each junction to
    produce a stochastic turn decision (Left/Straight/Right/U-turn).
    
    Advantages:
    - Goal-directed (unlike wall followers)
    - Avoids loops via memory (unlike random walk)
    - Local computation only (scales to large mazes)
    - No global map or frontier needed (low memory)
    
    Trade-offs:
    - Not guaranteed optimal (stochastic, local decisions)
    - Neural overhead per junction (12 ticks * 3 directions)
    - Performance degrades in highly fragmented mazes (difficulty > 5)
    """
    start = maze.start
    height = len(maze)
    width = len(maze[0])
    end = maze.end
    ex, ey = end
    sx, sy = start

    total_cells = width * height
    max_path_len = total_cells * 2
    # Pre-allocate path arrays (avoid list append overhead)
    path_x = array('i', [0]) * max_path_len
    path_y = array('i', [0]) * max_path_len
    path_len = 0

    # Visit counts: unsigned short array (0-65535), indexed by cell index
    visit_counts = array('H', [0]) * total_cells
    # Dead-end bitfield: 1 bit per cell, packed into 32-bit ints
    dead_ends = array('I', [0]) * ((total_cells + 31) >> 5)

    def idx(x: int, y: int) -> int:
        """Convert (x, y) to flat array index."""
        return y * width + x

    def visit_get(x: int, y: int) -> int:
        """Get visit count for cell."""
        return visit_counts[idx(x, y)]

    def visit_inc(x: int, y: int) -> None:
        """Increment visit count (saturating at 65535)."""
        i = idx(x, y)
        v = visit_counts[i] + 1
        if v < 65535:
            visit_counts[i] = v

    def dead_get(x: int, y: int) -> bool:
        """Check if cell is marked as dead end."""
        i = idx(x, y)
        return (dead_ends[i >> 5] >> (i & 31)) & 1

    def dead_set(x: int, y: int) -> None:
        """Mark cell as dead end."""
        i = idx(x, y)
        dead_ends[i >> 5] |= (1 << (i & 31))

    with SolverResult(
        algorithm="Lobotomized Fruit Fly (Shadow)",
        width=width,
        height=height,
        output_dir=output_dir,
        prefix="fruitfly",
        chunk_size=chunk_size,
    ) as result:
        x, y = sx, sy
        facing = get_initial_facing(sx, sy, width, height)

        # Record starting position
        path_x[path_len] = x
        path_y[path_len] = y
        path_len += 1
        result.record_search(x, y)
        visit_inc(x, y)

        # Cache row views to avoid repeated maze[y][x] lookups
        cur_y = -1
        row = up_row = down_row = None

        # Main navigation loop
        while (x, y) != end:
            result.operations += 1

            # Rebuild cached row views only when y changes (horizontal moves reuse them)
            if y != cur_y:
                cur_y = y
                row = maze[y]
                up_row = maze[y - 1] if y > 0 else None
                down_row = maze[y + 1] if y + 1 < height else None

            # Single-pass neighbor checks (4 absolute directions: N, E, S, W)
            n_open = up_row is not None and up_row[x] != 1
            e_open = x + 1 < width and row[x + 1] != 1
            s_open = down_row is not None and down_row[x] != 1
            w_open = x > 0 and row[x - 1] != 1

            # Apply dead-end filtering
            oN = n_open and not dead_get(x, y - 1)
            oE = e_open and not dead_get(x + 1, y)
            oS = s_open and not dead_get(x, y + 1)
            oW = w_open and not dead_get(x - 1, y)

            # Mark dead ends (cells with <= 1 open exit, excluding start)
            if (oN + oE + oS + oW) <= DEAD_END_THRESH and (x, y) != (sx, sy):
                dead_set(x, y)

            # Squared Euclidean distance to goal (avoids sqrt, preserves ordering)
            dx = ex - x
            dy = ey - y
            curr_dist = dx * dx + dy * dy

            # Relative directions: left, forward, right from current facing
            d_left = (facing - 1) & 3
            d_right = (facing + 1) & 3

            # Map absolute openings to relative (left, forward, right)
            open_arr = (oN, oE, oS, oW)      # dead-end filtered
            raw_arr = (n_open, e_open, s_open, w_open)  # raw (walls only)

            o0 = open_arr[d_left]
            o1 = open_arr[facing]
            o2 = open_arr[d_right]
            # Fallback to raw if all relative directions blocked by dead-end filter
            if not (o0 or o1 or o2):
                o0 = raw_arr[d_left]
                o1 = raw_arr[facing]
                o2 = raw_arr[d_right]

            # Compute goal gradient and visit penalty for each open relative direction
            if o0:
                lx = x + DIRS_X[d_left]
                ly = y + DIRS_Y[d_left]
                ndx = ex - lx
                ndy = ey - ly
                # Goal score: distance reduction (clamped to [-1, 1])
                g0 = curr_dist - (ndx * ndx + ndy * ndy)
                if g0 > 1.0:
                    g0 = 1.0
                elif g0 < -1.0:
                    g0 = -1.0
                p0 = visit_get(lx, ly) * VISIT_WEIGHT
            else:
                g0 = p0 = 0.0

            if o1:
                fx = x + DIRS_X[facing]
                fy = y + DIRS_Y[facing]
                ndx = ex - fx
                ndy = ey - fy
                g1 = curr_dist - (ndx * ndx + ndy * ndy)
                if g1 > 1.0:
                    g1 = 1.0
                elif g1 < -1.0:
                    g1 = -1.0
                p1 = visit_get(fx, fy) * VISIT_WEIGHT
            else:
                g1 = p1 = 0.0

            if o2:
                rx = x + DIRS_X[d_right]
                ry = y + DIRS_Y[d_right]
                ndx = ex - rx
                ndy = ey - ry
                g2 = curr_dist - (ndx * ndx + ndy * ndy)
                if g2 > 1.0:
                    g2 = 1.0
                elif g2 < -1.0:
                    g2 = -1.0
                p2 = visit_get(rx, ry) * VISIT_WEIGHT
            else:
                g2 = p2 = 0.0

            # Run neural decision circuit
            chosen_turn, neural_ops = decide_turn_inline(o0, o1, o2, g0, g1, g2, p0, p1, p2)
            result.operations += neural_ops + 3

            # Update facing and position
            facing = (facing + chosen_turn) & 3
            x += DIRS_X[facing]
            y += DIRS_Y[facing]

            # Record path
            path_x[path_len] = x
            path_y[path_len] = y
            path_len += 1
            result.record_search(x, y)
            visit_inc(x, y)

        # Pack final path into bitfield for SolverResult
        path_packed = array('I', [0]) * ((total_cells + 31) >> 5)
        for i in range(path_len):
            px = path_x[i]
            py = path_y[i]
            pidx = py * width + px
            path_packed[pidx >> 5] |= (1 << (pidx & 31))
        result.path_packed = path_packed
        result.steps = path_len - 1 if path_len > 0 else 0

        return result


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
    if not MAZE_FILE.exists():
        print("Error: maze.json not found. Run main.py first to generate a maze.")
        sys.exit(1)

    maze = BitMaze.from_json(MAZE_FILE)
    result = solve_fruitfly(maze)

    print("Labotimized fruitfly: aka my online friend Shapeless Shadow.\n")
    print_solved_maze(maze, result)
    print(f"\nSteps taken: {result.steps}")
    print(f"Total operations: {result.operations}")