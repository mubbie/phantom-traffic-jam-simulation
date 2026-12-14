"""
Author: Mubarak Idoko
Date: 2024-06-08

Function Definitions
"""

import csv
import math
import os
import random
from collections.abc import Sequence

import pygame

from car import Car
from colors import BLACK, GRASSY_GREEN, LANE_MARKINGS_COLOR, ROAD_COLOR
from constants import (
    COLLISION_DISTANCE,
    FAST_SPEED,
    FLUCTUATION_FLOOR,
    HEIGHT,
    MAX_FLUCTUATION,
    MIN_FLUCTUATION,
    NORMAL_SPEED,
    RADIUS,
    SLOW_SPEED,
    WIDTH,
)

TELEMETRY_FIELDNAMES = ['time', 'car_id', 'angle', 'speed', 'x', 'y']
BASE_ROAD_HALF_WIDTH = 40
BASE_CAR_SIZE = (35, 60)
# A 60 FPS frame jitters around 1.0 tick; only split frames that are clearly long.
MAX_SUBSTEP_SCALE = 1.5


class RotatedSpriteCache:
    """Bounded per-degree cache of rotated car sprites in display pixel format."""

    def __init__(self) -> None:
        self._tables: dict[int, list[tuple[pygame.Surface, int, int] | None]] = {}
        self._surfaces: dict[int, pygame.Surface] = {}

    def table_for(self, base_image: pygame.Surface) -> list[tuple[pygame.Surface, int, int] | None]:
        surf_id = id(base_image)
        table = self._tables.get(surf_id)
        if table is None:
            table = [None] * 360
            self._tables[surf_id] = table
            self._surfaces[surf_id] = base_image
        return table

    def get(self, base_image: pygame.Surface, angle: float) -> tuple[pygame.Surface, int, int]:
        bucket = int(angle + 0.5) % 360
        table = self.table_for(base_image)
        entry = table[bucket]
        if entry is None:
            rotated = pygame.transform.rotate(base_image, -bucket)
            if pygame.display.get_surface() is not None:
                rotated = rotated.convert_alpha()
            entry = (rotated, rotated.get_width() // 2, rotated.get_height() // 2)
            table[bucket] = entry
        return entry

    def get_from_table(
        self,
        base_image: pygame.Surface,
        table: list[tuple[pygame.Surface, int, int] | None],
        angle: float,
    ) -> tuple[pygame.Surface, int, int]:
        bucket = int(angle + 0.5) % 360
        entry = table[bucket]
        if entry is None:
            rotated = pygame.transform.rotate(base_image, -bucket)
            if pygame.display.get_surface() is not None:
                rotated = rotated.convert_alpha()
            entry = (rotated, rotated.get_width() // 2, rotated.get_height() // 2)
            table[bucket] = entry
        return entry

    def clear(self) -> None:
        self._tables.clear()
        self._surfaces.clear()


def compute_viewport(width: int, height: int) -> tuple[tuple[int, int], float, int, tuple[int, int]]:
    """Compute roundabout viewport geometry scaled to fit any window size."""
    w = max(1, int(width))
    h = max(1, int(height))
    scale = min(w, h) / float(min(WIDTH, HEIGHT))
    center = (w // 2, h // 2)
    radius = max(1.0, RADIUS * scale)
    road_half_width = max(1, round(BASE_ROAD_HALF_WIDTH * scale))
    car_w = max(2, round(BASE_CAR_SIZE[0] * scale))
    car_h = max(2, round(BASE_CAR_SIZE[1] * scale))
    return center, radius, road_half_width, (car_w, car_h)


def draw_lane_markings(
    screen: pygame.Surface,
    center: tuple[int, int] | None = None,
    radius: float | None = None,
    road_half_width: int = BASE_ROAD_HALF_WIDTH,
) -> None:
    """Draw dashed lane markings for the circular road."""
    cx, cy = center if center is not None else (WIDTH // 2, HEIGHT // 2)
    r = float(RADIUS if radius is None else radius)
    pad = max(1, round(5 * (r / RADIUS)))
    arc_radius = round(r) + pad
    if arc_radius <= 0:
        return
    rect = [cx - arc_radius, cy - arc_radius, 2 * arc_radius, 2 * arc_radius]
    thickness = max(1, min(arc_radius, round(8 * (road_half_width / BASE_ROAD_HALF_WIDTH))))
    dash_length = math.pi / 20
    gap_length = math.pi / 40
    step = dash_length + gap_length
    count = int(2 * math.pi / step)
    for i in range(count):
        start_angle = i * step
        end_angle = start_angle + dash_length
        pygame.draw.arc(screen, LANE_MARKINGS_COLOR, rect, start_angle, end_angle, thickness)


def build_background(
    width: int,
    height: int,
    center: tuple[int, int],
    radius: float,
    road_half_width: int,
) -> pygame.Surface:
    """Pre-render static grass, roundabout road, and lane markings."""
    surface = pygame.Surface((max(1, int(width)), max(1, int(height))))
    if pygame.display.get_surface() is not None:
        surface = surface.convert()
    surface.fill(GRASSY_GREEN)
    outer_r = max(1, round(radius) + road_half_width)
    inner_r = max(0, round(radius) - road_half_width)
    pygame.draw.circle(surface, ROAD_COLOR, center, outer_r)
    if inner_r > 0:
        pygame.draw.circle(surface, BLACK, center, inner_r)
    draw_lane_markings(surface, center=center, radius=radius, road_half_width=road_half_width)
    return surface


def scale_car_images(
    raw_images: Sequence[pygame.Surface],
    size: tuple[int, int],
) -> list[pygame.Surface]:
    """Scale loaded car sprites to size and convert for fast alpha blitting."""
    has_display = pygame.display.get_surface() is not None
    scaled = []
    for img in raw_images:
        surf = pygame.transform.scale(img, size)
        if has_display:
            surf = surf.convert_alpha()
        scaled.append(surf)
    return scaled


def min_angular_gap(
    num_cars: int,
    collision_distance: float = COLLISION_DISTANCE,
    radius: float = RADIUS,
) -> float:
    """Minimum safe forward angular spacing (degrees) for num_cars on the ring."""
    if num_cars <= 1 or radius <= 0.0:
        return 0.0
    ratio = min(1.0, max(0.0, collision_distance / (2.0 * radius)))
    desired_deg = 2.0 * math.degrees(math.asin(ratio))
    # Cap at a geometrically feasible spacing when cars are densely packed.
    max_feasible = (360.0 / num_cars) * 0.9
    return min(desired_deg, max_feasible)


def _is_cyclically_ordered(cars: Sequence[Car]) -> bool:
    n = len(cars)
    drops = 0
    for i in range(n):
        if cars[i]._angle > cars[(i + 1) % n]._angle:
            drops += 1
            if drops > 1:
                return False
    return True


def change_speeds(cars: list[Car]) -> None:
    """Slow down up to two cars and speed up up to two distinct cars."""
    n = len(cars)
    if n == 0:
        return
    if n == 1:
        cars[0].speed = SLOW_SPEED
        return
    slow_count = min(2, n // 2)
    fast_count = min(2, n - slow_count)
    chosen = random.sample(cars, slow_count + fast_count)
    for car in chosen[:slow_count]:
        car.speed = SLOW_SPEED
    for car in chosen[slow_count:]:
        car.speed = FAST_SPEED


def reset_speeds(cars: list[Car]) -> None:
    """Reset the speeds of cars to normal."""
    for car in cars:
        car.speed = NORMAL_SPEED


def fluctuate_speeds(cars: list[Car]) -> None:
    """Apply bounded random speed fluctuations."""
    for car in cars:
        fluctuation = random.uniform(MIN_FLUCTUATION, MAX_FLUCTUATION)
        updated = car._speed + fluctuation
        if updated < FLUCTUATION_FLOOR:
            updated = FLUCTUATION_FLOOR
        elif updated > FAST_SPEED:
            updated = FAST_SPEED
        car.speed = updated


def avoid_collisions(
    cars: list[Car],
    dt_scale: float = 1.0,
    radius: float = RADIUS,
) -> None:
    """Prevent cars from colliding or overtaking the car ahead in O(n) time."""
    n = len(cars)
    if n <= 1:
        return
    if not isinstance(dt_scale, (int, float)) or not math.isfinite(dt_scale) or dt_scale <= 0.0:
        dt_scale = 0.0

    ordered = cars if _is_cyclically_ordered(cars) else sorted(cars, key=lambda c: c._angle)
    safe_gap = min_angular_gap(n, COLLISION_DISTANCE, radius)

    # Two backward passes propagate speed limits cleanly around the ring.
    for _ in range(2):
        changed = False
        for i in range(n - 1, -1, -1):
            car = ordered[i]
            next_car = ordered[(i + 1) % n]
            gap = (next_car._angle - car._angle) % 360.0
            if gap <= safe_gap:
                if car._speed > next_car._speed:
                    car.speed = next_car._speed
                    changed = True
            elif dt_scale > 0.0:
                next_gap = gap + (next_car._speed - car._speed) * dt_scale
                if next_gap < safe_gap:
                    max_speed = (gap - safe_gap) / dt_scale + next_car._speed
                    max_speed = max(max_speed, 0.0)
                    if car._speed > max_speed:
                        car.speed = max_speed
                        changed = True
        if not changed:
            break


def step_cars(
    cars: list[Car],
    dt_scale: float = 1.0,
    radius: float = RADIUS,
) -> None:
    """Advance cars by dt_scale ticks using sub-steps so cars never tunnel or overlap."""
    if not cars:
        return
    if not isinstance(dt_scale, (int, float)) or not math.isfinite(dt_scale) or dt_scale <= 0.0:
        return

    steps = max(1, math.ceil(dt_scale / MAX_SUBSTEP_SCALE))
    sub_dt = dt_scale / steps
    for _ in range(steps):
        avoid_collisions(cars, dt_scale=sub_dt, radius=radius)
        for car in cars:
            car.update(sub_dt)


def distance(pos1: tuple[float, float], pos2: tuple[float, float]) -> float:
    """Calculate the Euclidean distance between two points."""
    return math.hypot(pos1[0] - pos2[0], pos1[1] - pos2[1])


def collect_telemetry(telemetry_data: list, cars: list[Car], time_counter: int) -> None:
    """Collect telemetry rows for all cars at the current simulation step."""
    append = telemetry_data.append
    for i, car in enumerate(cars):
        x, y = car.position()
        append((time_counter, i, car._angle, car._speed, x, y))


def write_telemetry(telemetry_file_path, telemetry_data: list, *, append: bool = False) -> None:
    """Write telemetry rows (tuples or dicts) to a CSV file."""
    path_str = os.fspath(telemetry_file_path)
    os.makedirs(os.path.dirname(path_str) or '.', exist_ok=True)
    mode = 'a' if append else 'w'
    with open(path_str, mode, newline='', encoding='utf-8') as csvfile:
        if telemetry_data and isinstance(telemetry_data[0], dict):
            writer = csv.DictWriter(csvfile, fieldnames=TELEMETRY_FIELDNAMES)
            if csvfile.tell() == 0:
                writer.writeheader()
            writer.writerows(telemetry_data)
        else:
            writer = csv.writer(csvfile)
            if csvfile.tell() == 0:
                writer.writerow(TELEMETRY_FIELDNAMES)
            writer.writerows(telemetry_data)


def load_car_asset_images(directory, filenames: list) -> list:
    """Load car sprite images from directory."""
    has_display = pygame.display.get_surface() is not None
    images = []
    for filename in filenames:
        img = pygame.image.load(os.path.join(directory, filename))
        if has_display:
            img = img.convert_alpha()
        images.append(img)
    return images
