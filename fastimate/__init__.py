import tomllib
from importlib.resources import files

with files(__package__).joinpath("config.toml").open("rb") as source:
    CONFIG = tomllib.load(source)
