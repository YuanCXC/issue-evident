"""
Find code content (variables/multiline code) in code chunks with variant matching and context display.

This module searches for variables or multiline code content in pre-processed JSON chunk files,
considering different naming conventions for variables and exact matching for multiline content.
"""
"""
some changes:
1. add varaiant priorities
2. add subtring match fallback
3. add line number
4. change to relative path
"""
import os
import re
import json
import fnmatch
from typing import List, Dict, Any, Optional, Tuple

# Global variable to store chunks data
CODE_CHUNKS: List[Dict[str, Any]] = []


def load_code_chunks_from_json(json_file_path: str) -> None:
    """Load chunks data from a JSON file and set the global CODE_CHUNKS."""
    global CODE_CHUNKS
    
    try:
        with open(json_file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
            CODE_CHUNKS = data.get('chunks', [])
            print(f"Loaded {len(CODE_CHUNKS)} code chunks from {json_file_path}")
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"Error loading chunks data from {json_file_path}: {e}")
        CODE_CHUNKS = []


def _generate_variable_variants(variable_name: str) -> List[Tuple[str, int]]:
    """
    Generate different variants of a variable name with priorities.
    
    Returns:
        List of (variant, priority) tuples where lower priority value = higher match quality
        Priority levels:
        0 = exact match (original name)
        1 = case variations (lower, upper, capitalize)
        2 = naming convention conversions (camelCase <-> snake_case)
    """
    variants = {}  # Use dict to track unique variants with their priorities
    
    # Priority 0: Original name (exact match)
    variants[variable_name] = 0
    
    # Priority 1: Case variations
    for case_variant in [variable_name.lower(), variable_name.upper(), variable_name.capitalize()]:
        if case_variant not in variants:
            variants[case_variant] = 1
    
    # camelCase to snake_case conversion
    def camel_to_snake(name: str) -> str:
        result = re.sub('([a-z0-9])([A-Z])', r'\1_\2', name)
        return result.lower()
    
    # snake_case to camelCase conversion
    def snake_to_camel(name: str) -> str:
        components = name.split('_')
        return components[0] + ''.join(word.capitalize() for word in components[1:])
    
    # Priority 2: Naming convention conversions
    for converted_variant in [camel_to_snake(variable_name), snake_to_camel(variable_name)]:
        if converted_variant and converted_variant not in variants:
            variants[converted_variant] = 2
    
    # Return as list of (variant, priority) tuples
    return [(v, p) for v, p in variants.items() if v]


def _find_variable_in_line(line: str, variable_variants: List[Tuple[str, int]]) -> Optional[Tuple[str, int]]:
    """
    Find if any variable variant appears in the line.
    
    Returns:
        Tuple of (matched_text, priority) or None if no match found
        matched_text: actual text found in the code (preserving original case/format)
        priority: priority level of the variant that matched
    """
    # Look for variable patterns, checking higher priority variants first
    # Sort by priority (lower = higher priority)
    sorted_variants = sorted(variable_variants, key=lambda x: x[1])
    
    for variant, priority in sorted_variants:
        # Pattern to match variable usage with capture groups to get actual text
        patterns = [
            rf'\b({re.escape(variant)})\b',      # Word boundary match
            rf'({re.escape(variant)})\s*=',      # Assignment
            rf'\.({re.escape(variant)})\b',      # Attribute access
            rf'({re.escape(variant)})\[',        # Indexing
            rf'({re.escape(variant)})\(',        # Function call
        ]
        
        for pattern in patterns:
            match = re.search(pattern, line, re.IGNORECASE)
            if match:
                # Return the matched text and its priority
                return (match.group(1), priority)
    
    return None


def _is_variable_name(content: str) -> bool:
    """
    Determine if content is a variable name or line-level code content.
    
    Returns True if content appears to be a variable name, False if it's code content.
    """
    content = content.strip()
    
    # Empty or very short content is likely a variable
    if len(content) <= 2:
        return True
    
    # Check for code patterns that indicate line-level content
    code_indicators = [
        '=',      # Assignment
        '(',      # Function calls
        '[',      # Indexing
        '{',      # Dictionary/set syntax
        '.',      # Attribute access
        ' ',      # Multiple words/tokens (variables are usually single tokens)
        '\t',     # Indentation
        ':',      # Colons (if statements, dict definitions, etc.)
        ';',      # Statement separators
        '+', '-', '*', '/', '%',  # Arithmetic operators
        '<', '>', '!',            # Comparison operators
        '"', "'",                 # String literals
        '#',      # Comments
    ]
    
    # If content contains typical code syntax, treat as line-level content
    for indicator in code_indicators:
        if indicator in content:
            return False
    
    # Check if it looks like a typical variable name pattern
    # Variables are usually alphanumeric with underscores, starting with letter/underscore
    variable_pattern = r'^[a-zA-Z_][a-zA-Z0-9_]*$'
    if re.match(variable_pattern, content):
        return True
    
    # Default to line-level content for anything else
    return False


def _filter_chunks_by_criteria(chunks: List[Dict[str, Any]], file_path: Optional[str],
                              start_line: Optional[int], end_line: Optional[int]) -> List[Dict[str, Any]]:
    """Filter chunks based on file path and line range criteria."""
    filtered_chunks = chunks
    
    # Filter by file path if provided
    if file_path:
        filtered_chunks = []
        for chunk in chunks:
            relative_path = chunk.get('relative_file_path', '')
            absolute_path = os.path.join(chunk.get('base_directory', ''), relative_path)
            
            if (fnmatch.fnmatch(relative_path, file_path) or 
                fnmatch.fnmatch(os.path.basename(relative_path), file_path) or
                fnmatch.fnmatch(absolute_path, file_path)):
                filtered_chunks.append(chunk)
    
    # Filter by line range if provided
    if start_line is not None or end_line is not None:
        line_filtered = []
        for chunk in filtered_chunks:
            chunk_start = chunk.get('start_line', 0)
            chunk_end = chunk.get('end_line', 0)
            
            # Check if chunk overlaps with specified range
            if start_line is not None and chunk_end < start_line:
                continue
            if end_line is not None and chunk_start > end_line:
                continue
            
            line_filtered.append(chunk)
        filtered_chunks = line_filtered
    
    return filtered_chunks


def _format_code_context_multi(content: str, start_line: int, match_line_offsets: List[int]) -> str:
    """Format context showing all lines where matches occur.
    
    Adds a '# <- MATCH' annotation at each line where the target content appears.
    Shows signature (first 3 lines) plus all matching lines with adaptive context:
    - If > 5 matches: show only matching lines (no context)
    - If > 2 matches: show prev/next 1 line per match
    - If <= 2 matches: show prev/next 2 lines per match
    """
    lines = content.split('\n')
    total_lines = len(lines)
    
    if not match_line_offsets:
        # Fallback to showing first 3 lines if no matches
        match_line_offsets = []
    
    # Track which lines are matches
    match_lines = set(match_line_offsets)
    
    # Adaptive context: more matches = less context per match
    # If > 5 matches, show only matching lines (no context)
    if len(match_line_offsets) > 5:
        context_size = 0
    elif len(match_line_offsets) > 2:
        context_size = 1
    else:
        context_size = 2
    
    # Always show first 3 lines (signature/docstring) plus all match lines with context
    shown_indices = set(range(min(3, total_lines)))
    
    # Add match lines and their context (adaptive prev/next lines)
    for match_idx in match_line_offsets:
        # Add the match line itself
        shown_indices.add(match_idx)
        # Add prev lines based on context_size (0 means no context)
        for offset in range(1, context_size + 1):
            if match_idx - offset >= 0:
                shown_indices.add(match_idx - offset)
        # Add next lines based on context_size (0 means no context)
        for offset in range(1, context_size + 1):
            if match_idx + offset < total_lines:
                shown_indices.add(match_idx + offset)
    
    # Sort indices for sequential output
    sorted_indices = sorted(shown_indices)
    
    formatted_lines = []
    prev_idx = -1
    
    for idx in sorted_indices:
        if idx >= total_lines:
            continue
        
        # Add gap indicator if there's a jump
        if prev_idx >= 0 and idx > prev_idx + 1:
            formatted_lines.append("    ...")
        
        line_no = start_line + idx
        line_content = lines[idx]
        annotation = "  # <- MATCH" if idx in match_lines else ""
        formatted_lines.append(f"{str(line_no).rjust(3, ' ')} | {line_content}{annotation}")
        
        prev_idx = idx
    
    # Add trailing ... if we didn't show the last line
    if sorted_indices and sorted_indices[-1] < total_lines - 1:
        formatted_lines.append("    ...")
    
    return '\n'.join(formatted_lines)


def find_code_content(content: str, file_path: Optional[str] = None,
                     start_line: Optional[int] = None, end_line: Optional[int] = None) -> str:
    """
    Find code content (variables/multiline code) in code chunks with variant matching for variables and context matching for multiline code.
    
    Args:
        content: Variable name or multiline code content to search for
        file_path: File name or glob pattern to filter results (optional)
        start_line: Optional region start line for filtering
        end_line: Optional region end line for filtering
        
    Returns:
        Formatted string with matching code content and their context
        
    Examples:
        >>> find_code_content("user_name")                    # Find user_name variants
        >>> find_code_content("userName", "*.py")             # Find in Python files only
        >>> find_code_content("if condition:\n    return True")  # Find exact multiline match
        >>> find_code_content("config", start_line=50, end_line=100)  # Find in line range
    """
    # Use pre-loaded chunks from config
    chunks = CODE_CHUNKS
    
    if not chunks:
        return "No chunks available"
    
    # Filter chunks by criteria
    filtered_chunks = _filter_chunks_by_criteria(chunks, file_path, start_line, end_line)
    
    if not filtered_chunks:
        return "No chunks found matching the specified criteria"
    
    # Detect if content is a variable name or line-level code content
    search_content = content.strip()
    is_variable = _is_variable_name(search_content)
    matches = []
    
    if is_variable:
        # Handle variable name with variant matching
        variable_variants = _generate_variable_variants(search_content)
        
        for chunk in filtered_chunks:
            chunk_content = chunk.get('content', '')
            chunk_start_line = chunk.get('start_line', 0)
            lines = chunk_content.split('\n')
            
            # Find ALL lines with variable matches in this chunk
            match_line_offsets = []
            found_variant = None
            best_priority = float('inf')
            
            for line_offset, line in enumerate(lines):
                found_match = _find_variable_in_line(line, variable_variants)
                if found_match:
                    variant, priority = found_match
                    match_line_offsets.append(line_offset)
                    # Track best match for reporting
                    if priority < best_priority:
                        found_variant = variant
                        best_priority = priority
            
            # Only add result if we found at least one match
            if match_line_offsets:
                # Format context showing all matching lines
                context = _format_code_context_multi(chunk_content, chunk_start_line, match_line_offsets)
                
                match_result = {
                    'file_path': chunk.get('relative_file_path', ''),
                    'chunk_name': chunk.get('name'),
                    'content_found': found_variant,
                    'start_line': chunk_start_line,
                    'end_line': chunk.get('end_line', chunk_start_line),
                    'context': context,
                    'chunk_type': chunk.get('chunk_type', 'code_chunk'),
                    'child_functions': chunk.get('child_functions', []),
                    'is_variable': True,
                    'priority': best_priority,
                    'match_line_offsets': match_line_offsets
                }
                matches.append(match_result)
    else:
        # Handle line-level code content (single-line or multi-line)
        search_lines = search_content.split('\n')
        is_multiline = len(search_lines) > 1
        
        for chunk in filtered_chunks:
            chunk_content = chunk.get('content', '')
            chunk_lines = chunk_content.split('\n')
            
            if is_multiline:
                # Multi-line code content matching - find ALL occurrences
                match_line_offsets = []
                for line_offset in range(len(chunk_lines) - len(search_lines) + 1):
                    # Check if multi-line pattern matches starting at this line
                    match_found = True
                    for i, search_line in enumerate(search_lines):
                        if (line_offset + i >= len(chunk_lines) or
                            search_line.strip() != chunk_lines[line_offset + i].strip()):
                            match_found = False
                            break
                    
                    if match_found:
                        # Add all lines of this match
                        for i in range(len(search_lines)):
                            match_line_offsets.append(line_offset + i)
                
                if match_line_offsets:
                    chunk_start_line = chunk.get('start_line', 0)
                    context = _format_code_context_multi(chunk_content, chunk_start_line, match_line_offsets)
                    
                    match_result = {
                        'file_path': chunk.get('relative_file_path', ''),
                        'chunk_name': chunk.get('name'),
                        'content_found': search_content,
                        'start_line': chunk_start_line,
                        'end_line': chunk.get('end_line', chunk_start_line),
                        'context': context,
                        'chunk_type': chunk.get('chunk_type', 'code_chunk'),
                        'child_functions': chunk.get('child_functions', []),
                        'is_variable': False,
                        'match_line_offsets': match_line_offsets
                    }
                    matches.append(match_result)
            else:
                # Single-line code content matching - find ALL occurrences
                match_line_offsets = []
                for line_offset, line in enumerate(chunk_lines):
                    if search_content.strip() == line.strip():
                        match_line_offsets.append(line_offset)
                
                if match_line_offsets:
                    chunk_start_line = chunk.get('start_line', 0)
                    context = _format_code_context_multi(chunk_content, chunk_start_line, match_line_offsets)
                    
                    match_result = {
                        'file_path': chunk.get('relative_file_path', ''),
                        'chunk_name': chunk.get('name'),
                        'content_found': search_content,
                        'start_line': chunk_start_line,
                        'end_line': chunk.get('end_line', chunk_start_line),
                        'context': context,
                        'chunk_type': chunk.get('chunk_type', 'code_chunk'),
                        'child_functions': chunk.get('child_functions', []),
                        'is_variable': False,
                        'match_line_offsets': match_line_offsets
                    }
                    matches.append(match_result)
    
    # Fallback: If no matches found with strict patterns, try substring matching
    if not matches and is_variable:
        for chunk in filtered_chunks:
            chunk_content = chunk.get('content', '')
            chunk_start_line = chunk.get('start_line', 0)
            lines = chunk_content.split('\n')
            
            # Find ALL lines with substring matches in this chunk
            match_line_offsets = []
            matched_text = None
            
            for line_offset, line in enumerate(lines):
                if search_content.lower() in line.lower():
                    match_line_offsets.append(line_offset)
                    # Get matched text from first occurrence
                    if matched_text is None:
                        line_lower = line.lower()
                        search_lower = search_content.lower()
                        match_start = line_lower.find(search_lower)
                        if match_start != -1:
                            matched_text = line[match_start:match_start + len(search_content)]
            
            if match_line_offsets:
                # Format context showing all matching lines
                context = _format_code_context_multi(chunk_content, chunk_start_line, match_line_offsets)
                
                match_result = {
                    'file_path': chunk.get('relative_file_path', ''),
                    'chunk_name': chunk.get('name'),
                    'content_found': matched_text,
                    'start_line': chunk_start_line,
                    'end_line': chunk.get('end_line', chunk_start_line),
                    'context': context,
                    'chunk_type': chunk.get('chunk_type', 'code_chunk'),
                    'child_functions': chunk.get('child_functions', []),
                    'is_variable': True,
                    'priority': 3,  # Lower priority for substring matches
                    'match_line_offsets': match_line_offsets
                }
                matches.append(match_result)
    
    if not matches:
        criteria_desc = []
        if file_path:
            criteria_desc.append(f"in files matching '{file_path}'")
        if start_line is not None or end_line is not None:
            line_range = f"lines {start_line or 'start'}-{end_line or 'end'}"
            criteria_desc.append(f"in {line_range}")
        
        criteria_str = " " + " and ".join(criteria_desc) if criteria_desc else ""
        return f"No code content found matching '{content}'{criteria_str}"
    
    # Check if search is too broad
    total_chunks = len(matches)
    total_matched_lines = sum(len(m.get('match_line_offsets', [])) for m in matches)
    
    if total_chunks > 30 or total_matched_lines > 200:
        return (f"Search is too broad: found {total_chunks} matching chunks with {total_matched_lines} total matched lines. Please refine your search.")
    
    # Sort matches by priority (lower priority value = better match)
    # Variable matches have 'priority' field, code content matches don't (treated as priority 0)
    matches.sort(key=lambda x: x.get('priority', 0))
    
    # Format results
    formatted_results = []
    for match in matches:
        # Determine chunk type label
        chunk_type = match['chunk_type']
        if chunk_type == 'class':
            chunk_label = "Class name"
        elif chunk_type == 'function':
            chunk_label = "Function name"
        elif chunk_type == 'code_chunk':
            chunk_label = "Code chunk"
        else:
            chunk_label = "Code chunk"  # Default for unknown types
        
        # Determine content label
        if match.get('is_variable', True):
            content_label = "Variable name"
        else:
            content_label = "Code content"
            
        formatted_result = f"""File path: {match['file_path']}
{chunk_label}: {match['chunk_name']}
{content_label}: {match['content_found']}
Start line: {match['start_line']}
End line: {match['end_line']}
Child functions: {', '.join(match['child_functions']) if match['child_functions'] else 'None'}
Content (skeleton):
{match['context']}"""
        formatted_results.append(formatted_result)
    
    return '\n\n'.join(formatted_results)