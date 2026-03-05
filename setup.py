from setuptools import setup, find_packages

setup(
    name="jaka_errorhandler",
    version="1.0.0",
    packages=find_packages(),
    install_requires=[
        "jaka_logger @ git+https://github.com/llienke/jaka_logger.git@v1.1.0",
    ],
    python_requires=">=3.5",
    description="Thread-safe error handler with strategy dispatch, built on jaka_logger",
    long_description=open("README.md", encoding="utf-8").read(),
    long_description_content_type="text/markdown",
    author="Lars Lienke",
    url="https://github.com/llienke/jaka_errorhandler",
    keywords="error-handling robotics jaka logging thread-safe",
    classifiers=[
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.5",
        "Programming Language :: Python :: 3.6",
        "Programming Language :: Python :: 3.7",
        "Programming Language :: Python :: 3.8",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
        "Topic :: Software Development :: Libraries",
        "Intended Audience :: Developers",
    ],
)