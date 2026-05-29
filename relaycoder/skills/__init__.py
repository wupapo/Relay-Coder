"""
Skills System — modular procedural guidance for agents.

Skills are NOT the orchestration engine. They act as operational
scaffolding that provides reusable engineering procedures and
context-efficient workflow augmentation.
"""

from relaycoder.skills.base_skill import Skill, SkillCategory
from relaycoder.skills.registry import SkillRegistry
from relaycoder.skills.loader import SkillLoader

__all__ = ["Skill", "SkillCategory", "SkillRegistry", "SkillLoader"]
