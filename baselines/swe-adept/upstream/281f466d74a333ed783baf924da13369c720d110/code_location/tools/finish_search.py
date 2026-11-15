"""
Finish tool for code location agent.
Signals that the search is complete and the agent is ready to provide next-step analysis.
"""


def finish_search() -> str:
    """
    Signal that the code location search is complete.
    
    This function is called when the agent has gathered sufficient information
    and is ready to provide next-step analysis.
    
    Returns:
        A confirmation message indicating the search is complete.
    """
    return "Search completed successfully. Ready for filtering analysis."