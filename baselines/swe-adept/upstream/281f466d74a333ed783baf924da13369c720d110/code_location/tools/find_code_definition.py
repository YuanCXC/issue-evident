"""
Find code definitions (functions/classes) using regex pattern matching and fuzzy matching.

This module searches for functions/classes in pre-processed JSON chunk files
using both regex patterns and fuzzy string matching algorithms.
"""
"""
some changes:
1. add line number
2. change to relative path
3. add exact and substring matching before regex and fuzzy
4. improve fuzzy matching with multiple metrics and adaptive parameters
"""
import os
import re
import json
import fnmatch
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple

# Global variable to store chunks data
FUNCTION_CLASS_CHUNKS: List[Dict[str, Any]] = []


def load_functions_from_json(json_file_path: str) -> None:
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

# Try to import rapidfuzz for fuzzy matching, fallback to basic if not available
try:
    from rapidfuzz import fuzz, process, distance
    HAS_RAPIDFUZZ = True
except ImportError:
    HAS_RAPIDFUZZ = False
    import difflib


def _calculate_ngram_similarity(target: str, candidate: str, n: int = 3) -> float:
    """Calculate n-gram similarity between two strings."""
    target_lower = target.lower()
    candidate_lower = candidate.lower()
    
    # Generate n-grams
    target_ngrams = set()
    candidate_ngrams = set()
    
    for i in range(len(target_lower) - n + 1):
        target_ngrams.add(target_lower[i:i + n])
    
    for i in range(len(candidate_lower) - n + 1):
        candidate_ngrams.add(candidate_lower[i:i + n])
    
    # Calculate Jaccard similarity
    if not target_ngrams and not candidate_ngrams:
        return 1.0
    if not target_ngrams or not candidate_ngrams:
        return 0.0
    
    intersection = len(target_ngrams.intersection(candidate_ngrams))
    union = len(target_ngrams.union(candidate_ngrams))
    
    return intersection / union if union > 0 else 0.0


def _calculate_jaro_winkler_similarity(target: str, candidate: str) -> float:
    """Calculate Jaro-Winkler similarity between two strings."""
    if HAS_RAPIDFUZZ:
        # Use RapidFuzz's Jaro-Winkler implementation
        return distance.JaroWinkler.normalized_similarity(target, candidate)
    else:
        # Manual Jaro-Winkler implementation
        target_lower = target.lower()
        candidate_lower = candidate.lower()
        
        if target_lower == candidate_lower:
            return 1.0
        
        # Simple approximation using basic string similarity
        return difflib.SequenceMatcher(None, target_lower, candidate_lower).ratio()


def _calculate_fuzzy_similarity(target: str, candidate: str) -> float:
    """Calculate combined fuzzy similarity using multiple character-level metrics."""
    target_lower = target.lower()
    candidate_lower = candidate.lower()
    
    # 1. N-gram similarity (character-level bigrams and trigrams)
    bigram_sim = _calculate_ngram_similarity(target, candidate, n=2)
    trigram_sim = _calculate_ngram_similarity(target, candidate, n=3)
    ngram_score = bigram_sim * 0.3 + trigram_sim * 0.7  # Weight trigrams more
    
    # 2. Jaro-Winkler similarity
    jaro_winkler_score = _calculate_jaro_winkler_similarity(target, candidate)
    
    # 3. RapidFuzz metrics (if available)
    if HAS_RAPIDFUZZ:
        ratio = fuzz.ratio(target, candidate) / 100.0
        partial_ratio = fuzz.partial_ratio(target, candidate) / 100.0
        token_sort_ratio = fuzz.token_sort_ratio(target, candidate) / 100.0
        token_set_ratio = fuzz.token_set_ratio(target, candidate) / 100.0
        
        rapidfuzz_score = (ratio * 0.3 + partial_ratio * 0.3 + 
                          token_sort_ratio * 0.2 + token_set_ratio * 0.2)
    else:
        # Fallback to difflib
        rapidfuzz_score = difflib.SequenceMatcher(None, target_lower, candidate_lower).ratio()
    
    # 4. Additional character-level metrics
    # Longest common subsequence ratio
    def lcs_ratio(s1: str, s2: str) -> float:
        if not s1 and not s2:
            return 1.0
        if not s1 or not s2:
            return 0.0
        
        m, n = len(s1), len(s2)
        dp = [[0] * (n + 1) for _ in range(m + 1)]
        
        for i in range(1, m + 1):
            for j in range(1, n + 1):
                if s1[i-1] == s2[j-1]:
                    dp[i][j] = dp[i-1][j-1] + 1
                else:
                    dp[i][j] = max(dp[i-1][j], dp[i][j-1])
        
        lcs_length = dp[m][n]
        return lcs_length / max(m, n)
    
    lcs_score = lcs_ratio(target_lower, candidate_lower)
    
    # 5. Combined weighted score
    # Weight the different metrics based on their effectiveness for function name matching
    combined_score = (
        ngram_score * 0.25 +        # N-gram similarity (good for partial matches)
        jaro_winkler_score * 0.30 +  # Jaro-Winkler (good for typos and reorderings)
        rapidfuzz_score * 0.35 +     # RapidFuzz metrics (comprehensive)
        lcs_score * 0.10             # LCS (good for subsequences)
    )
    
    return min(combined_score, 1.0)  # Ensure score doesn't exceed 1.0


def _is_regex_pattern(pattern: str) -> bool:
    """Check if the pattern contains regex metacharacters."""
    regex_chars = set(['[', ']', '(', ')', '{', '}', '*', '+', '?', '|', '^', '$', '\\', '.'])
    return any(char in pattern for char in regex_chars)


def _match_by_regex(pattern: str, function_names: List[str]) -> List[str]:
    """Match function names using regex pattern."""
    try:
        compiled_pattern = re.compile(pattern, re.IGNORECASE)
        return [name for name in function_names if compiled_pattern.search(name)]
    except re.error:
        # Invalid regex, return empty list
        return []


def _match_by_fuzzy(target: str, function_names: List[str], top_k: int = 10, threshold: float = 0.1) -> List[Tuple[str, float]]:
    """Match function names using fuzzy matching, return top-k results with scores."""
    similarities = []
    for name in function_names:
        score = _calculate_fuzzy_similarity(target, name)
        if score >= threshold:
            similarities.append((name, score))
    
    # Sort by score descending and return top-k
    similarities.sort(key=lambda x: x[1], reverse=True)
    return similarities[:top_k]


def _filter_by_file_path(chunks: List[Dict[str, Any]], file_path_pattern: Optional[str]) -> List[Dict[str, Any]]:
    """Filter chunks by file path pattern if provided."""
    if not file_path_pattern:
        return chunks
    
    filtered_chunks = []
    for chunk in chunks:
        relative_path = chunk.get('relative_file_path', '')
        absolute_path = os.path.join(chunk.get('base_directory', ''), relative_path)
        
        # Check if either relative or absolute path matches the pattern
        if (fnmatch.fnmatch(relative_path, file_path_pattern) or 
            fnmatch.fnmatch(os.path.basename(relative_path), file_path_pattern) or
            fnmatch.fnmatch(absolute_path, file_path_pattern)):
            filtered_chunks.append(chunk)
    
    return filtered_chunks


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
    
    This helps the agent understand WHY and HOW each child function is called,
    enabling intelligent branch selection during deep search.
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


def find_code_definition(definition_name: str, file_path: Optional[str] = None) -> str:
    """
    Find code definitions (functions/classes) using regex pattern matching and fuzzy matching.
    
    Args:
        definition_name: Function/class name or regex pattern to search for
        file_path: File name or glob pattern to filter results (optional)
        
    Returns:
        Formatted string with matching code definitions and their details
        
    Examples:
        >>> find_code_definition("format_results")           # Fuzzy match for function name
        >>> find_code_definition("_.*results")               # Regex pattern
        >>> find_code_definition("search", "*.py")           # Search in Python files only
        >>> find_code_definition(".*_utils", "search_*")     # Regex in specific files
    """
    # Use pre-loaded function chunks
    chunks = FUNCTION_CLASS_CHUNKS
    
    if not chunks:
        return "No function/class chunks available"
    
    # Filter by file path if provided
    if file_path:
        chunks = _filter_by_file_path(chunks, file_path)
    
    if not chunks:
        file_filter = f" in files matching '{file_path}'" if file_path else ""
        return f"No code definitions found matching '{definition_name}'{file_filter}"
    
    # Extract function/class names for matching
    definition_names = [chunk.get('name', '') for chunk in chunks]
    definition_names = [name for name in definition_names if name]  # Remove empty names
    
    # Track matches with priority: 0=exact, 1=substring, 2=regex, 3=fuzzy
    match_priority = {}
    
    # 0. Try exact and substring matching first (highest priority)
    definition_name_lower = definition_name.lower()
    for name in definition_names:
        name_lower = name.lower()
        # Case-insensitive exact match
        if name_lower == definition_name_lower:
            match_priority[name] = 0
        # Substring match (definition_name in candidate name)
        elif definition_name_lower in name_lower:
            if name not in match_priority:  # Don't override exact match
                match_priority[name] = 1
    
    # 1. Try regex matching
    if _is_regex_pattern(definition_name):
        regex_matches = _match_by_regex(definition_name, definition_names)
        for name in regex_matches:
            if name not in match_priority:  # Don't override exact/substring
                match_priority[name] = 2
    
    # 2. Try fuzzy matching with adaptive parameters based on previous matches
    num_previous_matches = len(match_priority)
    
    # Adaptive fuzzy matching parameters
    if num_previous_matches == 0:
        # No matches found - cast wide net
        top_k, threshold = 10, 0.1
    elif num_previous_matches <= 3:
        # Few matches - still search broadly but higher quality
        top_k, threshold = 10, 0.3
    elif num_previous_matches <= 5:
        # Moderate matches - increase threshold
        top_k, threshold = 10, 0.5
    else:
        # Many matches - be selective
        top_k, threshold = 5, 0.5
    
    fuzzy_matches = _match_by_fuzzy(definition_name, definition_names, top_k=top_k, threshold=threshold)
    for name, score in fuzzy_matches:
        if name not in match_priority:  # Don't override previous matches
            match_priority[name] = 3
    
    # 3. Collect matching chunks with priority
    all_results = []
    for chunk in chunks:
        chunk_name = chunk.get('name')
        if chunk_name in match_priority:
            result = {
                'file_path': chunk.get('relative_file_path', ''),
                'definition_name': chunk_name,
                'start_line': chunk.get('start_line'),
                'end_line': chunk.get('end_line'),
                'content': chunk.get('content', ''),
                'chunk_type': chunk.get('chunk_type'),
                'child_functions': chunk.get('child_functions', []),
                'priority': match_priority[chunk_name]
            }
            all_results.append(result)
    
    # Sort by priority (0=exact, 1=substring, 2=regex, 3=fuzzy)
    all_results.sort(key=lambda x: x['priority'])
    
    if not all_results:
        file_filter = f" in files matching '{file_path}'" if file_path else ""
        return f"No code definitions found matching '{definition_name}'{file_filter}"
    
    # Format results
    formatted_results = []
    for result in all_results:
        # Pass child_functions to format content as skeleton with call context
        formatted_content = _format_chunk_content(
            result['content'],
            result['start_line'],
            result['child_functions']
        )
        
        # Use appropriate label based on chunk_type
        chunk_type = result.get('chunk_type')
        if chunk_type == 'class':
            definition_label = "Class name"
        else:
            definition_label = "Function name"
        
        formatted_result = f"""File path: {result['file_path']}
{definition_label}: {result['definition_name']}
Start line: {result['start_line']}
End line: {result['end_line']}
Child functions: {', '.join(result['child_functions']) if result['child_functions'] else 'None'}
Content (skeleton):
{formatted_content}"""
        formatted_results.append(formatted_result)
    
    return '\n\n'.join(formatted_results)