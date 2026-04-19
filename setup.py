from setuptools import setup

setup(
    name="fuzzypatch",
    version="1.0.0",
    description="Fuzzy Text Patching Library",
    py_modules=["fuzzypatch"],
    python_requires=">=3.10",
    entry_points={
        "console_scripts": [
            "fuzzypatch=fuzzypatch:main",
        ],
    },
    classifiers=[
        "Programming Language :: Python :: 3",
        "License :: Other/Proprietary License",
        "Operating System :: OS Independent",
    ],
)
