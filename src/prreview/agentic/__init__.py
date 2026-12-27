"""Agent mode: LLM analysts that choose their own tools, directed by an LLM supervisor.

Design note: the default pipeline (`prreview.graph`) is not changed by this package. It stays the
reference for the TEST results and gives the "default rules" used whenever an agent is refused or fails.
"""
