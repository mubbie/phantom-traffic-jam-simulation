"""
Author: Mubarak Idoko
Date: 2024-06-08

Traffic Simulator (with Pygame)
Pygame docs: https://www.pygame.org/docs/
"""

import csv
import math
import os
import random

import pygame

from car import Car
from constants import (
    CAR_ASSETS_DIR,
    CAR_IMAGE_FILENAMES,
    FPS,
    HEIGHT,
    NORMAL_SPEED,
    NUM_CARS,
    RADIUS,
    TELEMETRY_FILE,
    WIDTH,
)
from functions import (
    TELEMETRY_FIELDNAMES,
    RotatedSpriteCache,
    build_background,
    change_speeds,
    collect_telemetry,
    compute_viewport,
    fluctuate_speeds,
    load_car_asset_images,
    reset_speeds,
    scale_car_images,
    step_cars,
)

MAX_FRAME_DT = 0.25  # Clamp huge stalls (e.g. system suspend) to 0.25s


def main(telemetry_file=TELEMETRY_FILE, num_cars: int = NUM_CARS, fps: int = FPS):
    pygame.init()
    try:
        run_simulation(telemetry_file, num_cars=num_cars, fps=fps)
    finally:
        pygame.quit()


def _frame_dt_seconds(clock, fps: int) -> float:
    raw_ms = clock.tick(fps)
    if isinstance(raw_ms, (int, float)) and math.isfinite(raw_ms) and raw_ms > 0:
        return min(raw_ms / 1000.0, MAX_FRAME_DT)
    return 1.0 / max(1, fps)


def run_simulation(telemetry_file, num_cars: int = NUM_CARS, fps: int = FPS):
    fps = max(1, int(fps))
    num_cars = max(0, int(num_cars))

    window_size = (WIDTH, HEIGHT)
    screen = pygame.display.set_mode(window_size, pygame.RESIZABLE)
    pygame.display.set_caption("Traffic Simulator")

    center, display_radius, road_half_width, car_size = compute_viewport(*window_size)
    background = build_background(window_size[0], window_size[1], center, display_radius, road_half_width)

    raw_car_images = load_car_asset_images(CAR_ASSETS_DIR, CAR_IMAGE_FILENAMES)
    car_images = scale_car_images(raw_car_images, car_size)
    sprite_cache = RotatedSpriteCache()
    sprite_tables = [sprite_cache.table_for(img) for img in car_images]

    car_sprite_indices = [random.randrange(len(car_images)) for _ in range(num_cars)]
    cars = [
        Car(
            angle=i * (360.0 / num_cars),
            speed=NORMAL_SPEED,
            image=car_images[car_sprite_indices[i]],
        )
        for i in range(num_cars)
    ]
    car_tables = [sprite_tables[idx] for idx in car_sprite_indices]

    path_str = os.fspath(telemetry_file)
    os.makedirs(os.path.dirname(path_str) or '.', exist_ok=True)

    run = True
    clock = pygame.time.Clock()
    time_counter = 0
    sim_ticks = 0.0
    next_fluctuation = 0.0
    next_change = 0.0
    next_reset = None
    fluctuation_interval = float(FPS)
    dt_scale = FPS / float(fps)
    telemetry_data = []

    window_resized_type = getattr(pygame, "WINDOWSIZECHANGED", None)

    with open(path_str, 'w', newline='', encoding='utf-8') as csvfile:
        writer = csv.writer(csvfile)
        writer.writerow(TELEMETRY_FIELDNAMES)

        while run:
            resized_to = None
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    run = False
                elif event.type == pygame.VIDEORESIZE:
                    resized_to = (max(1, int(event.w)), max(1, int(event.h)))
                elif window_resized_type is not None and event.type == window_resized_type:
                    resized_to = (max(1, int(event.x)), max(1, int(event.y)))

            if resized_to is not None and resized_to != window_size:
                window_size = resized_to
                screen = pygame.display.set_mode(window_size, pygame.RESIZABLE)
                center, display_radius, road_half_width, car_size = compute_viewport(*window_size)
                background = build_background(
                    window_size[0], window_size[1], center, display_radius, road_half_width
                )
                car_images = scale_car_images(raw_car_images, car_size)
                sprite_cache.clear()
                sprite_tables = [sprite_cache.table_for(img) for img in car_images]
                car_tables = [sprite_tables[idx] for idx in car_sprite_indices]
                for idx, car in enumerate(cars):
                    car.image = car_images[car_sprite_indices[idx]]

            # Apply scheduled traffic events using simulated time (FPS-independent).
            if sim_ticks >= next_fluctuation:
                fluctuate_speeds(cars)
                next_fluctuation = sim_ticks + fluctuation_interval

            if sim_ticks >= next_change:
                change_speeds(cars)
                next_change = sim_ticks + random.randint(400, 600)
                next_reset = sim_ticks + random.randint(100, 200)
            elif next_reset is not None and sim_ticks >= next_reset:
                reset_speeds(cars)
                next_reset = None

            # Collision avoidance + movement (sub-stepped at low FPS to prevent tunneling).
            step_cars(cars, dt_scale=dt_scale, radius=RADIUS)

            # Render cached static background and batched pre-rotated car sprites.
            screen.blit(background, (0, 0))
            use_default_geom = (center == (WIDTH // 2, HEIGHT // 2) and display_radius == RADIUS)
            get_from_table = sprite_cache.get_from_table
            blit_items = []
            blit_append = blit_items.append
            for idx, car in enumerate(cars):
                img = car.image
                if img is None:
                    continue
                x, y = car.position() if use_default_geom else car.position(center=center, radius=display_radius)
                angle = car._angle
                table = car_tables[idx]
                bucket = int(angle + 0.5) % 360
                entry = table[bucket]
                if entry is None:
                    entry = get_from_table(img, table, angle)
                surf, hw, hh = entry
                blit_append((surf, (int(x) - hw, int(y) - hh)))
            if blit_items:
                screen.blits(blit_items, doreturn=False)

            # Collect telemetry in canonical roundabout coordinates.
            collect_telemetry(telemetry_data=telemetry_data, cars=cars, time_counter=time_counter)

            time_counter += 1
            sim_ticks += dt_scale

            # Flush one second of frames at a time so long sessions stay bounded in memory.
            if time_counter % fps == 0:
                writer.writerows(telemetry_data)
                csvfile.flush()
                telemetry_data.clear()

            pygame.display.flip()
            dt_sec = _frame_dt_seconds(clock, fps)
            dt_scale = dt_sec * FPS

        if telemetry_data:
            writer.writerows(telemetry_data)
            csvfile.flush()
            telemetry_data.clear()


if __name__ == "__main__":
    main()
