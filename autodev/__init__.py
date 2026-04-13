"""
AutoDev -- autonomous development loop.

Build -> audit -> fix -> advance. Never stop.

Core loop:
  1. Pick a project from the backlog (or generate one)
  2. roadmap_builder breaks it into tasks
  3. Agent executes tasks (carry_forward keeps the chain going)
  4. overengineered audits the output
  5. If findings: generate fix roadmap, go to 3
  6. If clean: mark project complete, go to 1
"""

__version__ = "0.1.0"
