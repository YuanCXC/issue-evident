import re
import json
import os

def _add_line_numbers(content: str, start_line: int = 1) -> str:
    """Add line numbers to content string in the format: '  1 | content'."""
    if not content:
        return content
    
    lines = content.split('\n')
    
    numbered_lines = []
    for i, line in enumerate(lines, start=start_line):
        numbered_lines.append(f"{str(i).rjust(3, ' ')} | {line}")
    
    return '\n'.join(numbered_lines)

def _normalize_key(key: str) -> str:
    """Normalize a key string for comparison by removing extra spaces and converting to lowercase."""
    return key.strip().lower()

def _is_function_or_class_name_key(key: str) -> bool:
    """Check if key represents a function or class name with various LLM-generated variants."""
    normalized = _normalize_key(key)
    function_variants = [
        "function name", "function_name", "function", "func name", "func_name", "func",
        "method name", "method_name", "method"
    ]
    class_variants = [
        "class name", "class_name", "class", "classname"
    ]
    return normalized in function_variants or normalized in class_variants

def _is_start_line_key(key: str) -> bool:
    """Check if key represents start line with various LLM-generated variants."""
    normalized = _normalize_key(key)
    start_variants = [
        "start line", "start_line", "starting line", "starting_line", "start",
        "line start", "line_start", "begin line", "begin_line", "beginning line", "beginning_line"
    ]
    return normalized in start_variants

def _is_end_line_key(key: str) -> bool:
    """Check if key represents end line with various LLM-generated variants."""
    normalized = _normalize_key(key)
    end_variants = [
        "end line", "end_line", "ending line", "ending_line", "end",
        "line end", "line_end", "final line", "final_line", "last line", "last_line"
    ]
    return normalized in end_variants

def _is_file_path_key(key: str) -> bool:
    """Check if key represents a file path with various LLM-generated variants."""
    normalized = _normalize_key(key)
    file_path_variants = [
        "file path", "file_path", "filepath", "file", "path",
        "filename", "file name", "file_name"
    ]
    return normalized in file_path_variants

def extract_code_location(text: str) -> str:
    """Extract content between <code_location> tags."""
    pattern = r'<code_location>(.*?)</code_location>'
    match = re.search(pattern, text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text.strip()

def get_code_content(code_location_raw, code_chunk_file):    
    with open(code_chunk_file, 'r', encoding='utf-8') as f:
        total_data = json.load(f)
        
    abs_path = total_data["metadata"]["base_directory"]
    chunks_data = total_data.get('chunks', [])

    code_location = extract_code_location(code_location_raw)
    entries = code_location.split('\n\n')
    entry_list = []
    
    # Parse all entries first
    for entry in entries:
        entry_dict = {}
        entry = entry.strip()
        if not entry:
            continue
            
        lines = entry.split('\n')
        for line in lines:
            line = line.strip()
            if not line or ': ' not in line:
                continue
                
            key, value = line.split(': ', 1)
            if _is_file_path_key(key):
                key = "File path"
            elif _is_function_or_class_name_key(key):
                key = "name"
            elif _is_start_line_key(key):
                key = "start_line"
                try:
                    value = int(value.strip())
                except ValueError:
                    continue
            elif _is_end_line_key(key):
                key = "end_line"
                try:
                    value = int(value.strip())
                except ValueError:
                    continue

            entry_dict[key.strip()] = value.strip() if isinstance(value, str) else value

        if entry_dict:  # Only add non-empty entries
            entry_list.append(entry_dict)

    # Remove entries without file path
    entry_list = [entry for entry in entry_list if entry.get('File path')]
    
    # Remove duplicates based on File path and name
    seen = set()
    unique_entries = []
    for entry in entry_list:
        file_path = entry.get('File path', '')
        name = entry.get('name', '')
        unique_key = (file_path, name)
        
        if unique_key not in seen:
            seen.add(unique_key)
            unique_entries.append(entry)
    
    entry_list = unique_entries

    # Handle entries with file path only vs specific chunks
    for entry in entry_list:
        file_path = entry.get('File path')

        # Check if entry only contains file path (no specific function/class info)
        has_specific_info = (
            entry.get('name') or
            entry.get('start_line') or
            entry.get('end_line')
        )
        
        if not has_specific_info:
            # Read entire file when only file path is provided
            file_found = False
            actual_file_path = file_path
            
            # If file_path is absolute, try it directly
            if os.path.isabs(file_path):
                if os.path.exists(file_path):
                    file_found = True
                    actual_file_path = file_path
            else:
                # file_path is relative - try combining with abs_path
                # This handles cases like file_path="astropy/cosmology/tests/test_parameter.py"
                # with abs_path="/Users/.../temporal/astropy"
                # resulting in "/Users/.../temporal/astropy/astropy/cosmology/tests/test_parameter.py"
                potential_path = os.path.join(abs_path, file_path)
                if os.path.exists(potential_path):
                    file_found = True
                    actual_file_path = potential_path
            
            if file_found:
                try:
                    with open(actual_file_path, 'r', encoding='utf-8', errors='replace') as f:
                        content = f.read()
                        # For entire file, start from line 1
                        entry['content'] = _add_line_numbers(content, start_line=1)
                        entry['chunk_type'] = 'entire_file'
                        entry['name'] = 'Entire File'
                except Exception as e:
                    entry['content'] = f'Error reading file: {str(e)}'
                    entry['chunk_type'] = 'error'
                    entry['name'] = 'Error'
            else:
                entry['content'] = f'File not found: {file_path}'
                entry['chunk_type'] = 'error'
                entry['name'] = 'Error'
            continue
    
    # Match entries with chunks data (only for entries with specific info)
    for entry in entry_list:
        # Skip entries that were already handled as entire files or errors
        if entry.get('chunk_type') == 'entire_file' or entry.get('chunk_type') == 'error':
            continue
        
        file_path = entry.get('File path')  # Get file path for current entry
        
        # Track matching status
        found_path_match = False  # Track if we found any chunk with matching path
        found_complete_match = False  # Track if we found chunk with matching path AND name
        entry_name = entry.get('name')
            
        for data in chunks_data:
            data_path = os.path.join(data.get('base_directory', ''), data.get('relative_file_path', ''))
            relative_data_path = data.get('relative_file_path', '')
            
            # Check if paths match
            path_match = False
            
            if not os.path.isabs(file_path):
                # file_path is relative - compare with relative_data_path
                if file_path == relative_data_path:
                    path_match = True
            else:
                # file_path is absolute - compare with full data_path
                if file_path == data_path:
                    path_match = True
            
            if path_match:
                found_path_match = True
                
                # Check if name matches (or if no name was specified)
                name_match = True
                if entry_name and entry_name != data.get('name'):
                    name_match = False
                    
                if name_match:
                    # Found complete match - use this chunk
                    content = data.get('content', '')
                    # For chunks, use the actual start_line from entry or data
                    start_line = data.get('start_line', 1)
                    entry['content'] = _add_line_numbers(content, start_line=start_line)
                    entry['chunk_type'] = data.get('chunk_type', '')
                    entry['child_functions'] = data.get('child_functions', [])
                    found_complete_match = True
                    break
                # If name doesn't match, continue checking other chunks in the same file
        
        # After checking all chunks, set appropriate error if needed
        if not found_complete_match:
            if found_path_match:
                # Found file but not the specific function/class
                entry['content'] = f"Function/class name '{entry_name}' not found in file '{file_path}'"
                entry['chunk_type'] = 'error'
                entry['name'] = 'Name Not Found'
            else:
                # File not found in chunks at all
                entry['content'] = f'File not found: {file_path}'
                entry['chunk_type'] = 'error'
                entry['name'] = 'File Not Found'
    
    return entry_list

def format_code_content(code_location_raw, code_chunk_file):
    """Format code content from code location and chunk file."""
    entry_list = get_code_content(code_location_raw, code_chunk_file)
    
    if not entry_list:
        return "No actual code content found"
    
    formatted_sections = []
    
    for entry in entry_list:
        section = "----------------------\n"
        
        # File path
        file_path = entry.get('File path', 'Unknown')
        section += f"File path: {file_path}\n"
        
        # Handle different chunk types
        chunk_type = entry.get('chunk_type', '')
        name = entry.get('name', 'Unknown')
        content = entry.get('content', '')
        
        if chunk_type == 'entire_file':
            section += f"Entire file content:\n{content}\n"
        elif chunk_type == 'error':
            section += f"Error: {content}\n"
        else:
            # Class/Function name
            if chunk_type == 'class':
                section += f"Class name: {name}\n"
            elif chunk_type == 'function':
                section += f"Function name: {name}\n"
            else:
                section += f"Code name: {name}\n"
            
            # Code content
            section += f"Code content:\n{content}\n"
        
        section += "----------------------"
        formatted_sections.append(section)
    
    return "\n\n".join(formatted_sections)


def parse_code_locations(text: str) -> list:
    """Parse code locations from text containing <code_location> tags into structured data.
    
    Args:
        text: Text containing <code_location> tags with code location information
        
    Returns:
        List of dictionaries containing parsed location information with only these keys:
        - File path: Path to the file
        - Class name: Name of the class (if present)
        - Function name: Name of the function (if present)
        - Start line: Starting line number (if present)
        - End line: Ending line number (if present)
    """
    # Handle None or empty text
    if not text:
        return []
    
    # Extract content between <code_location> tags
    code_location = extract_code_location(text)
    if not code_location:
        return []
    
    # Reuse existing parsing logic from get_code_content
    entries = code_location.split('\n\n')
    entry_list = []
    
    for entry in entries:
        entry_dict = {}
        entry = entry.strip()
        if not entry:
            continue
            
        lines = entry.split('\n')
        for line in lines:
            line = line.strip()
            if not line or ': ' not in line:
                continue
                
            key, value = line.split(': ', 1)
            normalized_key = _normalize_key(key)
            
            # Use existing helper functions for robust key detection
            if _is_file_path_key(key):
                entry_dict["File path"] = value.strip()
            elif _is_function_or_class_name_key(key):
                # Distinguish between class and function by checking the key text
                if 'class' in normalized_key:
                    entry_dict["Class name"] = value.strip()
                elif 'function' in normalized_key or 'method' in normalized_key or 'func' in normalized_key:
                    entry_dict["Function name"] = value.strip()
                else:
                    # Default to function name if unclear
                    entry_dict["Function name"] = value.strip()
            elif _is_start_line_key(key):
                try:
                    entry_dict["Start line"] = int(value.strip())
                except ValueError:
                    continue
            elif _is_end_line_key(key):
                try:
                    entry_dict["End line"] = int(value.strip())
                except ValueError:
                    continue
            # Ignore any other keys not in the allowed list

        if entry_dict:  # Only add non-empty entries
            entry_list.append(entry_dict)
    
    return entry_list