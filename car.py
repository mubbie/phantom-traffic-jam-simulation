"""
Author: Mubarak Idoko
Date: 2024-06-08

Car Class
"""

import math

import pygame

from constants import HEIGHT, RADIUS, WIDTH


def _sanitize_angle(angle: float) -> float:
    if not isinstance(angle, (int, float)) or not math.isfinite(angle):
        return 0.0
    normalized = float(angle) % 360.0
    if normalized >= 360.0 or normalized == 0.0:
        return 0.0
    return normalized


def _sanitize_speed(speed: float) -> float:
    if not isinstance(speed, (int, float)) or not math.isfinite(speed) or speed <= 0.0:
        return 0.0
    return float(speed)


class Car:
    """Car on the circular roundabout."""

    __slots__ = (
        "_angle",
        "_cos",
        "_default_pos",
        "_sin",
        "_speed",
        "_trig_angle",
        "image",
    )

    def __init__(self, angle: float, speed: float, image: pygame.Surface | None):
        self._angle = _sanitize_angle(angle)
        self._speed = _sanitize_speed(speed)
        self.image = image
        self._trig_angle: float | None = None
        self._cos = 1.0
        self._sin = 0.0
        self._default_pos: tuple[float, float] | None = None

    @property
    def angle(self) -> float:
        return self._angle

    @angle.setter
    def angle(self, value: float) -> None:
        sanitized = _sanitize_angle(value)
        if sanitized != self._angle:
            self._angle = sanitized
            self._trig_angle = None
            self._default_pos = None

    @property
    def speed(self) -> float:
        return self._speed

    @speed.setter
    def speed(self, value: float) -> None:
        self._speed = _sanitize_speed(value)

    def _ensure_trig(self) -> None:
        rad = math.radians(self._angle)
        c = math.cos(rad)
        s = math.sin(rad)
        self._cos = c
        self._sin = s
        self._trig_angle = self._angle
        self._default_pos = (WIDTH // 2 + RADIUS * c, HEIGHT // 2 + RADIUS * s)

    def update(self, dt_scale: float = 1.0) -> None:
        """Advance the car's angle by speed * dt_scale (in 60Hz tick units)."""
        if not isinstance(dt_scale, (int, float)) or not math.isfinite(dt_scale) or dt_scale <= 0.0:
            return
        speed = self._speed
        if speed == 0.0:
            return
        new_angle = self._angle + speed * dt_scale
        if new_angle >= 360.0:
            new_angle %= 360.0
            if new_angle >= 360.0:
                new_angle = 0.0
        elif not math.isfinite(new_angle):
            return
        self._angle = new_angle
        self._trig_angle = None
        self._default_pos = None

    def draw(
        self,
        screen: pygame.Surface,
        center: tuple[int, int] | None = None,
        radius: float | None = None,
        sprite_cache=None,
    ) -> None:
        """Draw car on screen."""
        if self.image is None:
            return
        x, y = self.position(center=center, radius=radius)
        if sprite_cache is not None:
            rotated_image, half_w, half_h = sprite_cache.get(self.image, self._angle)
            screen.blit(rotated_image, (int(x) - half_w, int(y) - half_h))
            return
        rotated_image = pygame.transform.rotate(self.image, -self._angle)
        screen.blit(rotated_image, rotated_image.get_rect(center=(int(x), int(y))))

    def position(
        self,
        center: tuple[int, int] | None = None,
        radius: float | None = None,
    ) -> tuple[float, float]:
        """Get the car's (x, y) coordinates on the roundabout."""
        if center is None and radius is None:
            pos = self._default_pos
            if pos is not None:
                return pos
            self._ensure_trig()
            return self._default_pos  # type: ignore[return-value]
        if self._trig_angle != self._angle:
            self._ensure_trig()
        cx, cy = center if center is not None else (WIDTH // 2, HEIGHT // 2)
        r = RADIUS if radius is None else radius
        return cx + r * self._cos, cy + r * self._sin
