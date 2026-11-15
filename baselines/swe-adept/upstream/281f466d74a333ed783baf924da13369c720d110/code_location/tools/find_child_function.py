"""
Find child functions/classes using exact match on function name and file path.

This module searches for functions/classes in pre-processed JSON chunk files
using exact matching for both the definition name and file path.
"""
import os
import json
from typing import List, Dict, Any, Optional

# Global variable to store chunks data
FUNCTION_CLASS_CHUNKS: List[Dict[str, Any]] = []


def load_child_functions_from_json(json_file_path: str) -> None:
    """Load chunks data from a JSON file and set the global FUNCTION_CLASS_CHUNKS."""
    global FUNCTION_CLASS_CHUNKS
    
    try:
        with open(json_file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
            code_chunks = data.get('chunks', [])
            FUNCTION_CLASS_CHUNKS = [chunk for chunk in code_chunks if chunk.get("chunk_type") == 'function' or chunk.get("chunk_type") == 'class']
            print(f"Loaded {len(FUNCTION_CLASS_CHUNKS)} function/class from {json_file_path}")
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"Error loading chunks data from {json_file_path}: {e}")
        FUNCTION_CLASS_CHUNKS = []


def _find_call_lines(content: str, child_functions: List[str]) -> Dict[int, List[str]]:
    """Find which lines in content call each child function.
    
    Returns a dict mapping line_index (0-based) -> list of child function names called on that line.
    """
    if not child_functions:
        return {}
    
    lines = content.split('\n')
    call_lines: Dict[int, List[str]] = {}
    
    # Extract just the function names from "file.py:function_name" format
    func_names = {}
    for child in child_functions:
        if ':' in child:
            func_name = child.split(':')[-1]
        else:
            func_name = child
        func_names[child] = func_name
    
    # Check each line for function calls
    for line_idx, line in enumerate(lines):
        for child_loc, func_name in func_names.items():
            # Look for function call pattern: func_name( or .func_name(
            patterns = [
                f'{func_name}(',           # Direct call: func()
                f'.{func_name}(',          # Method call: obj.func()
                f' {func_name}(',          # Call after space: x = func()
                f'({func_name}(',          # Call in parens: (func())
                f'={func_name}(',          # Immediate assign: x=func()
            ]
            for pattern in patterns:
                if pattern in line:
                    if line_idx not in call_lines:
                        call_lines[line_idx] = []
                    if child_loc not in call_lines[line_idx]:
                        call_lines[line_idx].append(child_loc)
                    break
    
    return call_lines


def _format_chunk_content(content: str, start_line: int, child_functions: List[str] = None) -> str:
    """Format chunk content as a skeleton: signature + lines where child functions are called.
    
    This creates a compact view that shows:
    1. First 3 lines (usually signature/docstring start)
    2. Lines where child functions are called
    3. Annotations showing which child function is called on each line
    """
    lines = content.split('\n')
    formatted_lines = []
    
    # Find lines that call child functions
    call_lines = _find_call_lines(content, child_functions) if child_functions else {}
    
    # Always show first 3 lines (signature/docstring)
    signature_lines = min(3, len(lines))
    shown_indices = set(range(signature_lines))
    
    # Add call lines (no extra context)
    for call_idx in call_lines.keys():
        shown_indices.add(call_idx)
    
    # Sort indices for sequential output
    sorted_indices = sorted(shown_indices)
    
    # Format output with gap indicators
    prev_idx = -1
    for idx in sorted_indices:
        if idx >= len(lines):
            continue
            
        # Add gap indicator if there's a jump
        if prev_idx >= 0 and idx > prev_idx + 1:
            formatted_lines.append("    ...")
        
        line_no = start_line + idx
        line_content = lines[idx]
        
        # Annotate lines that call child functions
        if idx in call_lines:
            # Create short annotation with just function names
            called_funcs = [loc.split(':')[-1] for loc in call_lines[idx]]
            annotation = f"  # -> {', '.join(called_funcs)}"
            formatted_lines.append(f"{str(line_no).rjust(3, ' ')} | {line_content}{annotation}")
        else:
            formatted_lines.append(f"{str(line_no).rjust(3, ' ')} | {line_content}")
        
        prev_idx = idx
    
    # Add trailing ... if we didn't show the last line
    if sorted_indices and sorted_indices[-1] < len(lines) - 1:
        formatted_lines.append("    ...")
    
    return '\n'.join(formatted_lines)


def find_child_function(function_name: str, file_path: str) -> str:
    """
    Find code definitions (functions/classes) using exact matching on both function name and file path.
    
    Args:
        function_name: Exact function/class name to search for (required)
        file_path: Exact relative file path to search in (required)
        
    Returns:
        Formatted string with matching code definition and its details
        
    Examples:
        >>> find_child_function("Parameter", "astropy/cosmology/parameter.py")
        >>> find_child_function("__init__", "astropy/cosmology/core.py")
    """
    # Use pre-loaded function chunks
    chunks = FUNCTION_CLASS_CHUNKS
    
    if not chunks:
        return "No function chunks available"
    
    # Find exact matches for both function_name and file_path
    matched_chunk = None
    for chunk in chunks:
        chunk_name = chunk.get('name')
        chunk_file_path = chunk.get('relative_file_path', '')
        
        # Exact match on both name and file path
        if chunk_name == function_name and chunk_file_path == file_path:
            matched_chunk = chunk
            break
    
    if not matched_chunk:
        return f'No exact match found for function "{function_name}" in file "{file_path}"'
    
    # Format the result with skeleton view
    child_funcs = matched_chunk.get('child_functions', [])
    formatted_content = _format_chunk_content(
        matched_chunk['content'],
        matched_chunk['start_line'],
        child_funcs
    )
    
    # Use appropriate label based on chunk_type
    chunk_type = matched_chunk.get('chunk_type', 'code_chunk')
    if chunk_type == 'class':
        definition_label = "Class name"
    elif chunk_type == 'function':
        definition_label = "Function name"
    else:
        definition_label = "Code chunk"
    
    formatted_result = f"""File path: {matched_chunk['relative_file_path']}
{definition_label}: {matched_chunk['name']}
Start line: {matched_chunk['start_line']}
End line: {matched_chunk['end_line']}
Child functions: {', '.join(child_funcs) if child_funcs else 'None'}
Content (skeleton):
{formatted_content}"""
    
    return formatted_result