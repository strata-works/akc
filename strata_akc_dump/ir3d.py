"""Neutral intermediate representation (IR) for Encarta 3-D Virtual Tour scenes.

This module defines the contract consumed by all later reverse-engineering
tasks (DirectX `.x` reader, `.3cl`/`.3sc`/`.3cm`/`.32d` readers, and any
downstream renderer/exporter). Keep these dataclasses format-agnostic: no
reader-specific fields should leak in here.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Material:
    name: str
    diffuse: tuple = (1.0, 1.0, 1.0, 1.0)
    texture: str | None = None


@dataclass
class Mesh:
    name: str
    vertices: list = field(default_factory=list)
    faces: list = field(default_factory=list)
    normals: list = field(default_factory=list)
    uvs: list = field(default_factory=list)
    face_material: list = field(default_factory=list)
    materials: list = field(default_factory=list)
    # Per-vertex (r, g, b) 0-255 tuples; empty when untextured/unknown.
    # Convention: non-empty `vertices` with EMPTY `faces` denotes a point
    # cloud (e.g. Encarta 3DVT `.3cl`); `colors`, when present, has one
    # entry per vertex.
    colors: list = field(default_factory=list)


@dataclass
class Node:
    name: str
    transform: list = field(default_factory=lambda: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])
    mesh: Mesh | None = None
    children: list = field(default_factory=list)


@dataclass
class Light:
    name: str
    kind: str = "point"
    position: tuple | None = None
    color: tuple | None = None


@dataclass
class Hotspot:
    id: str
    text: str = ""
    anchor: tuple = (0.0, 0.0, 0.0, 0.0)
    icon: int | None = None
    macros: dict = field(default_factory=dict)


@dataclass
class Scene:
    nodes: list = field(default_factory=list)
    lights: list = field(default_factory=list)
    hotspots: list = field(default_factory=list)
    load_sequence: list = field(default_factory=list)
