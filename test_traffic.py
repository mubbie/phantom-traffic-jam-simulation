import csv
import gc
import math
import os
import random
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from car import Car
from constants import (
    CAR_ASSETS_DIR,
    CAR_IMAGE_FILENAMES,
    COLLISION_DISTANCE,
    FAST_SPEED,
    FLUCTUATION_FLOOR,
    FPS,
    NORMAL_SPEED,
    NUM_CARS,
    RADIUS,
    SLOW_SPEED,
)
from functions import (
    RotatedSpriteCache,
    avoid_collisions,
    change_speeds,
    collect_telemetry,
    distance,
    fluctuate_speeds,
    load_car_asset_images,
    min_angular_gap,
    reset_speeds,
    scale_car_images,
    step_cars,
    write_telemetry,
)
from traffic_sim import MAX_FRAME_DT, _frame_dt_seconds, main


class _FixedClock:
    def __init__(self, ms_per_frame: float):
        self._ms = ms_per_frame

    def tick(self, _fps: int) -> float:
        return self._ms


class SimulationTests(unittest.TestCase):
    def test_collision_wraps_to_first_car(self):
        cars = [Car(1, 0.5, None), Car(359, 1, None)]
        avoid_collisions(cars)
        self.assertEqual(cars[1].speed, 0.5)
        avoid_collisions([])

    def test_headless_session_flushes_final_frames(self):
        events = [[] for _ in range(FPS + 2)] + [[pygame.event.Event(pygame.QUIT)]]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "stats.csv"
            with patch("pygame.event.get", side_effect=events), patch("pygame.time.Clock"):
                main(path)
            with path.open(encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), len(events) * NUM_CARS)
            self.assertEqual(rows[-1]["time"], str(len(events) - 1))
            self.assertFalse(pygame.get_init())

    def test_no_overlaps_or_pass_throughs(self):
        for num_cars in (10, 20, 50):
            random.seed(5)
            cars = [
                Car(angle=i * (360.0 / num_cars), speed=NORMAL_SPEED, image=None)
                for i in range(num_cars)
            ]
            safe_gap = min_angular_gap(num_cars, COLLISION_DISTANCE, RADIUS)
            next_change = 0
            next_reset = None

            for t in range(3600):  # 60 simulated seconds
                if t % 60 == 0:
                    fluctuate_speeds(cars)
                if t == next_change:
                    change_speeds(cars)
                    next_change = t + random.randint(400, 600)
                    next_reset = t + random.randint(100, 200)
                elif t == next_reset:
                    reset_speeds(cars)
                    next_reset = None

                prev_gaps = [
                    (cars[(i + 1) % num_cars].angle - cars[i].angle) % 360.0
                    for i in range(num_cars)
                ]
                step_cars(cars, dt_scale=1.0, radius=RADIUS)

                for i in range(num_cars):
                    nxt = cars[(i + 1) % num_cars]
                    gap = (nxt.angle - cars[i].angle) % 360.0
                    self.assertGreaterEqual(gap, safe_gap - 1e-6)
                    self.assertFalse(
                        gap > 300.0 and prev_gaps[i] < 60.0,
                        f"pass-through detected for {num_cars} cars at step {t}",
                    )
                    if num_cars <= 20:
                        self.assertGreaterEqual(
                            distance(cars[i].position(), nxt.position()),
                            COLLISION_DISTANCE - 1e-4,
                        )

    def test_unsorted_cars_and_wraparound_platoon_braking(self):
        safe_gap = min_angular_gap(4, COLLISION_DISTANCE, RADIUS)
        # Deliberately pass cars out of angular order across the 359 -> 0 seam.
        lead = Car(2.0, SLOW_SPEED, None)
        c3 = Car(360.0 + 2.0 - safe_gap, FAST_SPEED, None)
        c2 = Car(360.0 + 2.0 - 2 * safe_gap, FAST_SPEED, None)
        c1 = Car(360.0 + 2.0 - 3 * safe_gap, FAST_SPEED, None)
        cars = [c2, lead, c1, c3]

        step_cars(cars, dt_scale=1.0, radius=RADIUS)
        for car in (c1, c2, c3):
            self.assertLessEqual(car.speed, SLOW_SPEED + 1e-9)

        ordered = sorted(cars, key=lambda c: c.angle)
        for i, car in enumerate(ordered):
            nxt = ordered[(i + 1) % len(ordered)]
            gap = (nxt.angle - car.angle) % 360.0
            self.assertGreaterEqual(gap, safe_gap - 1e-6)

    def test_negative_nan_inf_inputs_sanitized(self):
        bad_cars = [
            Car(-45.0, -5.0, None),
            Car(730.0, float("nan"), None),
            Car(float("nan"), float("inf"), None),
            Car(float("inf"), float("-inf"), None),
        ]
        for car in bad_cars:
            self.assertTrue(math.isfinite(car.angle))
            self.assertGreaterEqual(car.angle, 0.0)
            self.assertLess(car.angle, 360.0)
            self.assertTrue(math.isfinite(car.speed))
            self.assertGreaterEqual(car.speed, 0.0)

        car = Car(10.0, 1.0, None)
        car.speed = -2.0
        self.assertEqual(car.speed, 0.0)
        car.speed = float("nan")
        self.assertEqual(car.speed, 0.0)
        car.speed = float("inf")
        self.assertEqual(car.speed, 0.0)
        car.angle = float("nan")
        self.assertEqual(car.angle, 0.0)
        car.angle = -1e-17
        self.assertGreaterEqual(car.angle, 0.0)
        self.assertLess(car.angle, 360.0)

        car.speed = 1.0
        for bad_dt in (-1.0, 0.0, float("nan"), float("inf"), float("-inf")):
            before = car.angle
            car.update(bad_dt)
            self.assertEqual(car.angle, before)

        avoid_collisions(bad_cars, dt_scale=float("nan"))
        step_cars(bad_cars, dt_scale=float("inf"))
        fluctuate_speeds(bad_cars)
        for c in bad_cars:
            x, y = c.position()
            self.assertTrue(math.isfinite(x) and math.isfinite(y))
            self.assertGreaterEqual(c.speed, SLOW_SPEED)
            self.assertLessEqual(c.speed, FAST_SPEED)

    def test_fluctuations_never_drop_below_floor(self):
        # Random fluctuations alone must not slow cars below the floor; only
        # braking behind another car may.
        random.seed(1234)
        cars = [Car(i * 30.0, FLUCTUATION_FLOOR, None) for i in range(12)]
        cars.append(Car(359.0, SLOW_SPEED, None))
        for _ in range(500):
            fluctuate_speeds(cars)
            for car in cars:
                self.assertGreaterEqual(car.speed, FLUCTUATION_FLOOR)
                self.assertLessEqual(car.speed, FAST_SPEED)

    def test_fps_and_timestep_independence(self):
        # Free-flowing single car should travel identical degrees in 5s at 10, 60, and 240 FPS.
        traveled = {}
        for fps in (10, 60, 240):
            car = Car(0.0, NORMAL_SPEED, None)
            dt_scale = FPS / float(fps)
            total = 0.0
            for _ in range(fps * 5):
                prev = car.angle
                step_cars([car], dt_scale=dt_scale, radius=RADIUS)
                total += (car.angle - prev) % 360.0
            traveled[fps] = total

        self.assertAlmostEqual(traveled[10], traveled[60], places=5)
        self.assertAlmostEqual(traveled[240], traveled[60], places=5)
        self.assertAlmostEqual(traveled[60], 300.0, places=5)

        # Low FPS (5 FPS -> dt_scale=12) must not tunnel fast car through slow car.
        safe_gap = min_angular_gap(2, COLLISION_DISTANCE, RADIUS)
        slow = Car(30.0, SLOW_SPEED, None)
        fast = Car(10.0, FAST_SPEED, None)
        for _ in range(20):
            step_cars([fast, slow], dt_scale=FPS / 5.0, radius=RADIUS)
            gap = (slow.angle - fast.angle) % 360.0
            self.assertGreaterEqual(gap, safe_gap - 1e-6)
            self.assertLess(gap, 180.0)

        # Extreme stall clamped to MAX_FRAME_DT.
        self.assertEqual(_frame_dt_seconds(_FixedClock(10_000.0), FPS), MAX_FRAME_DT)

    def test_window_resize_handling(self):
        events = [
            [pygame.event.Event(pygame.VIDEORESIZE, w=1600, h=900)],
            [pygame.event.Event(pygame.VIDEORESIZE, w=400, h=300)],
            [pygame.event.Event(pygame.VIDEORESIZE, w=40, h=40)],
            [pygame.event.Event(pygame.VIDEORESIZE, w=1, h=1)],
            [pygame.event.Event(pygame.VIDEORESIZE, w=1200, h=200)],
            [pygame.event.Event(pygame.QUIT)],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "resize.csv"
            with patch("pygame.event.get", side_effect=events), patch(
                "pygame.time.Clock", return_value=_FixedClock(1000.0 / FPS)
            ):
                main(path, num_cars=6, fps=FPS)
            with path.open(encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), len(events) * 6)
            for row in rows:
                self.assertTrue(math.isfinite(float(row["x"])))
                self.assertTrue(math.isfinite(float(row["y"])))

    def test_small_car_counts_do_not_crash(self):
        for n in (0, 1, 2, 3):
            cars = [Car(i * (360.0 / max(1, n)), NORMAL_SPEED, None) for i in range(n)]
            change_speeds(cars)
            fluctuate_speeds(cars)
            step_cars(cars, dt_scale=1.0)
            reset_speeds(cars)

        events = [[], [pygame.event.Event(pygame.QUIT)]]
        for n in (0, 1, 2, 3):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / f"n{n}.csv"
                with patch("pygame.event.get", side_effect=events), patch("pygame.time.Clock"):
                    main(path, num_cars=n)

    def test_write_telemetry_supports_dicts_and_tuples(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mixed.csv"
            write_telemetry(
                path,
                [{"time": 0, "car_id": 0, "angle": 0.0, "speed": 1.0, "x": 900.0, "y": 500.0}],
                append=False,
            )
            write_telemetry(path, [(1, 0, 1.0, 1.0, 899.9, 506.9)], append=True)
            with path.open(encoding="utf-8") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["time"], "0")
            self.assertEqual(rows[1]["time"], "1")

    def test_long_run_30min_memory_stable(self):
        pygame.init()
        try:
            pygame.display.set_mode((200, 200), pygame.RESIZABLE)
            raw = load_car_asset_images(CAR_ASSETS_DIR, CAR_IMAGE_FILENAMES)
            imgs = scale_car_images(raw, (35, 60))
            cache = RotatedSpriteCache()
            tables = [cache.table_for(im) for im in imgs]
            cars = [Car(i * (360.0 / NUM_CARS), NORMAL_SPEED, imgs[i % len(imgs)]) for i in range(NUM_CARS)]
            car_tables = [tables[i % len(imgs)] for i in range(NUM_CARS)]

            random.seed(99)
            tracemalloc.start()
            samples = {}
            telemetry_data = []
            with tempfile.TemporaryDirectory() as tmp:
                tf = Path(tmp) / "long.csv"
                with tf.open("w", newline="", encoding="utf-8") as fh:
                    writer = csv.writer(fh)
                    writer.writerow(["time", "car_id", "angle", "speed", "x", "y"])
                    # 18,000 frames at 10 FPS (dt_scale=6) = 108,000 simulated 60Hz ticks (30 min).
                    dt_scale = 6.0
                    sim_ticks = 0.0
                    next_fluct = 0.0
                    next_change = 0.0
                    next_reset = None
                    for t in range(18_000):
                        if sim_ticks >= next_fluct:
                            fluctuate_speeds(cars)
                            next_fluct = sim_ticks + FPS
                        if sim_ticks >= next_change:
                            change_speeds(cars)
                            next_change = sim_ticks + random.randint(400, 600)
                            next_reset = sim_ticks + random.randint(100, 200)
                        elif next_reset is not None and sim_ticks >= next_reset:
                            reset_speeds(cars)
                            next_reset = None
                        step_cars(cars, dt_scale=dt_scale, radius=RADIUS)
                        for idx, car in enumerate(cars):
                            cache.get_from_table(car.image, car_tables[idx], car.angle)
                        collect_telemetry(telemetry_data, cars, t)
                        sim_ticks += dt_scale
                        if (t + 1) % 10 == 0:
                            writer.writerows(telemetry_data)
                            telemetry_data.clear()
                        if (t + 1) in (3_000, 18_000):  # 5 min and 30 min simulated
                            gc.collect()
                            samples[t + 1] = tracemalloc.get_traced_memory()[0]
            tracemalloc.stop()

            # Sprite cache is strictly bounded at <= 360 entries per base sprite.
            for tbl in tables:
                self.assertLessEqual(sum(1 for e in tbl if e is not None), 360)

            growth_kib = (samples[18_000] - samples[3_000]) / 1024.0
            self.assertLess(abs(growth_kib), 512.0, f"heap grew by {growth_kib:.1f} KiB over 25 simulated minutes")
        finally:
            pygame.quit()
