"""Local registry adapter for a standalone invocation of IBM's static scorer."""
registry = {}


def register(name, scorer):
    registry[name] = scorer
