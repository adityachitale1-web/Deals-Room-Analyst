# Procedures (procedural memory)

Each file is a standard operating procedure for one agent, written like a skill file:
YAML front matter (name, agent, when to use it, the tools it may call) and the steps.

The engine loads these at run time. When a model key is set, each agent's procedure is
added to its instructions, so changing a file here changes how the agent works without a
code change. Every run records which procedures (and which version of each) it followed,
in the episode log.
