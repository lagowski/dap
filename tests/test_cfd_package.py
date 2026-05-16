"""TDD RED-phase tests for packages/cfd scaffolding."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_cfd_package_importable():
    """import cfd succeeds and module is not None."""
    import cfd

    assert cfd is not None


def test_cfd_has_version():
    """cfd.__version__ exists and matches semver pattern."""
    import cfd

    assert hasattr(cfd, "__version__")
    assert re.match(r"^\d+\.\d+\.\d+", cfd.__version__)


def test_cfd_nodes_subpackage_exists():
    """import cfd.nodes succeeds and is a package."""
    import cfd.nodes

    assert hasattr(cfd.nodes, "__path__")


def test_cfd_package_has_pyproject():
    """packages/cfd/pyproject.toml exists with correct project name."""
    pyproject = ROOT / "packages" / "cfd" / "pyproject.toml"
    assert pyproject.exists()
    content = pyproject.read_text()
    assert '[project]' in content
    assert 'name = "dap-cfd"' in content


def test_cfd_readme_exists():
    """packages/cfd/README.md exists and mentions cfd."""
    readme = ROOT / "packages" / "cfd" / "README.md"
    assert readme.exists()
    content = readme.read_text()
    assert len(content) > 0
    assert "cfd" in content.lower()


def test_cfd_src_layout_correct():
    """src/cfd/__init__.py exists; old flat __init__.py removed."""
    src_init = ROOT / "packages" / "cfd" / "src" / "cfd" / "__init__.py"
    flat_init = ROOT / "packages" / "cfd" / "__init__.py"
    assert src_init.exists()
    assert not flat_init.exists()
