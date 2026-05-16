# dap-cfd

CFD research pipeline nodes for the dap engine.

This package provides the scaffolding for CFD (stock research) pipeline nodes
that are registered and run by the dap orchestration system. Node
implementations are added by subsequent tasks (008–016).

## Structure

```
packages/cfd/
├── pyproject.toml
├── README.md
└── src/
    └── cfd/
        ├── __init__.py
        └── nodes/
            └── __init__.py
```
