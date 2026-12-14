import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
from car import Car
from constants import FPS, NUM_CARS
from functions import avoid_collisions
from traffic_sim import main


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
