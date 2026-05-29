"""
Skill Registry — discovers and indexes available skills.

Scans the skills directory for skill.yaml files and builds
a searchable index of skill metadata. Does NOT load full
skill content into memory until requested.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from relaycoder.skills.base_skill import Skill, SkillCategory
from relaycoder.utils.logger import get_logger

logger = get_logger("skill_registry")


class SkillRegistry:
    """
    Discovers and manages available skills.

    Scans the skills directory structure for skill.yaml files,
    builds an index of skill metadata, and provides lookup
    by category, name, or task matching.
    """

    def __init__(self, skills_dir: Optional[Path] = None):
        if skills_dir is None:
            # Default: skills/ directory relative to this file's package
            skills_dir = Path(__file__).parent
        self.skills_dir = skills_dir
        self._skills: dict[str, Skill] = {}  # skill_id -> Skill
        self._loaded: bool = False

    def discover(self):
        """
        Scan the skills directory and load all skill definitions.

        Looks for skill.yaml files in immediate subdirectories:
          skills/debugging/skill.yaml
          skills/testing/skill.yaml
          etc.
        """
        self._skills.clear()
        count = 0

        if not self.skills_dir.exists():
            logger.warning("skills_dir_missing", path=str(self.skills_dir))
            self._loaded = True
            return

        for subdir in sorted(self.skills_dir.iterdir()):
            if not subdir.is_dir() or subdir.name.startswith("_"):
                continue

            skill_file = subdir / "skill.yaml"
            if not skill_file.exists():
                # Also check for skill.yml
                skill_file = subdir / "skill.yml"
                if not skill_file.exists():
                    continue

            try:
                skill = self._load_skill_file(skill_file)
                if skill:
                    self._skills[skill.id] = skill
                    count += 1
            except Exception as e:
                logger.warning(
                    "skill_load_failed",
                    path=str(skill_file),
                    error=str(e)[:200],
                )

        self._loaded = True
        logger.info("skills_discovered", count=count)

    def _load_skill_file(self, path: Path) -> Optional[Skill]:
        """Load a skill from a YAML file."""
        try:
            import yaml
        except ImportError:
            # Fallback: try loading as a simple key-value format
            return self._load_skill_fallback(path)

        content = path.read_text(encoding="utf-8")
        data = yaml.safe_load(content)
        if not data or not isinstance(data, dict):
            return None

        return Skill.from_dict(data)

    def _load_skill_fallback(self, path: Path) -> Optional[Skill]:
        """Load skill without PyYAML (basic parsing)."""
        import json
        content = path.read_text(encoding="utf-8")

        # Try JSON first (some skills might use .yaml extension with JSON)
        try:
            data = json.loads(content)
            return Skill.from_dict(data)
        except json.JSONDecodeError:
            pass

        # Basic YAML-like parsing for simple flat structures
        data: dict = {}
        current_key = ""
        current_list: list = []

        for line in content.split("\n"):
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue

            if stripped.startswith("- "):
                # List item
                if current_key:
                    current_list.append(stripped[2:].strip().strip('"').strip("'"))
            elif ":" in stripped and not stripped.startswith(" "):
                # Save previous list if any
                if current_key and current_list:
                    data[current_key] = current_list
                    current_list = []

                key, _, value = stripped.partition(":")
                current_key = key.strip()
                value = value.strip().strip('"').strip("'")
                if value:
                    data[current_key] = value
                else:
                    current_list = []

        # Save last list
        if current_key and current_list:
            data[current_key] = current_list

        if data:
            return Skill.from_dict(data)
        return None

    def get_skill(self, skill_id: str) -> Optional[Skill]:
        """Get a skill by its ID (category/name)."""
        if not self._loaded:
            self.discover()
        return self._skills.get(skill_id)

    def get_skills_by_category(self, category: SkillCategory) -> list[Skill]:
        """Get all skills in a category."""
        if not self._loaded:
            self.discover()
        return [
            s for s in self._skills.values()
            if s.category == category
        ]

    def search_skills(self, query: str) -> list[Skill]:
        """Search skills by name, description, or tags."""
        if not self._loaded:
            self.discover()

        query_lower = query.lower()
        results = []
        for skill in self._skills.values():
            if (query_lower in skill.name.lower()
                    or query_lower in skill.description.lower()
                    or any(query_lower in tag.lower() for tag in skill.tags)):
                results.append(skill)
        return results

    def get_all_skills(self) -> list[Skill]:
        """Get all registered skills."""
        if not self._loaded:
            self.discover()
        return list(self._skills.values())

    def get_skill_summary(self) -> list[dict]:
        """Get a lightweight summary of all skills for display."""
        if not self._loaded:
            self.discover()
        return [
            {
                "id": s.id,
                "name": s.name,
                "category": s.category.value,
                "description": s.description[:100],
                "triggers": len(s.triggers),
            }
            for s in self._skills.values()
        ]
