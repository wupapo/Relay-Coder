from setuptools import setup, find_packages

setup(
    name="relaycoder",
    version="0.2.0",
    description="Multi-agent coding relay system with provider-agnostic LLM support, skills, and engineering memory",
    author="RelayCoder",
    packages=find_packages(),
    python_requires=">=3.11",
    install_requires=[
        "httpx>=0.27.0",
        "pydantic>=2.0",
        "pydantic-settings>=2.0",
        "click>=8.0",
        "rich>=13.0",
        "python-dotenv>=1.0",
        "aiosqlite>=0.19.0",
        "structlog>=24.0",
        "tiktoken>=0.7.0",
        "pyyaml>=6.0",
    ],
    extras_require={
        "redis": ["redis>=5.0"],
        "crypto": ["cryptography>=42.0"],
    },
    entry_points={
        "console_scripts": [
            "relaycoder=relaycoder.main:cli",
        ],
    },
    package_data={
        "relaycoder": ["skills/*/skill.yaml"],
    },
)
 