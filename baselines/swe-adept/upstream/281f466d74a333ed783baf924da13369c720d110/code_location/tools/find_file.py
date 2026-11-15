from pathlib import Path
import sys
import ast

# Global variable to store the repository path
REPO_PATH: str = None


def set_repo_path(repo_path: str) -> None:
    """Set the global repository path for file searches."""
    global REPO_PATH
    REPO_PATH = repo_path
    print(f"Repository path set to: {REPO_PATH}")


def _get_file_skeleton(file_path: Path) -> str:
    """
    Extract skeleton (classes and functions) from a Python file.
    Returns formatted string showing code structure.
    """
    if not file_path.suffix == '.py':
        return ""  # Only process Python files
    
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        
        tree = ast.parse(content)
        skeleton_lines = []
        
        # Only process top-level definitions (direct children of Module)
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                # Class definition
                line = f"class {node.name}:"
                skeleton_lines.append(f"{str(node.lineno).rjust(3, ' ')} | {line}")
                
                # Get methods in this class
                for item in node.body:
                    if isinstance(item, ast.FunctionDef):
                        args = ", ".join([a.arg for a in item.args.args])
                        line = f"    def {item.name}({args}):"
                        skeleton_lines.append(f"{str(item.lineno).rjust(3, ' ')} | {line}")
                    elif isinstance(item, ast.AsyncFunctionDef):
                        args = ", ".join([a.arg for a in item.args.args])
                        line = f"    async def {item.name}({args}):"
                        skeleton_lines.append(f"{str(item.lineno).rjust(3, ' ')} | {line}")
            
            elif isinstance(node, ast.FunctionDef):
                # Top-level function
                args = ", ".join([a.arg for a in node.args.args])
                line = f"def {node.name}({args}):"
                skeleton_lines.append(f"{str(node.lineno).rjust(3, ' ')} | {line}")
            
            elif isinstance(node, ast.AsyncFunctionDef):
                # Top-level async function
                args = ", ".join([a.arg for a in node.args.args])
                line = f"async def {node.name}({args}):"
                skeleton_lines.append(f"{str(node.lineno).rjust(3, ' ')} | {line}")
        
        return "\n".join(skeleton_lines) if skeleton_lines else ""
    
    except Exception as e:
        # If parsing fails, return empty (don't show error for non-Python or malformed files)
        return ""


def find_file(file_name: str, dir_path: str = ".") -> None:
    """
    Recursively find files named `file_name` under `dir_path` within temporal/ directory.
    Supports glob-style patterns in `file_name` (e.g., '*.txt').
    The dir_path is searched within temporal/ directory structure.
    Supports paths like ".", "cextern", or "/astropy/constants".
    If multiple directories match, searches in all of them.
    """
    # Use global REPO_PATH
    temporal_base = Path(REPO_PATH)
    
    # If dir_path is ".", search entire temporal/ directory
    if dir_path == ".":
        bases = [temporal_base]
    else:
        # Handle relative path operators
        if dir_path.startswith("./"):
            # "./tests" -> "tests" (relative to repo root)
            clean_path = dir_path[2:]  # Remove "./"
            direct_path = temporal_base / clean_path
            if direct_path.is_dir():
                bases = [direct_path]
            else:
                print(f"Directory {dir_path} not found")
                return
        elif dir_path.startswith("../"):
            # "../project" -> navigate up from repo root
            resolved_path = (temporal_base / dir_path).resolve()
            if resolved_path.is_dir():
                bases = [resolved_path]
            else:
                print(f"Directory {dir_path} not found")
                return
        else:
            # Strip leading slash if present (e.g., "/astropy/constants" -> "astropy/constants")
            clean_path = dir_path.strip("/")
            
            # Try direct path first (e.g., "astropy/constants")
            direct_path = temporal_base / clean_path
            if direct_path.is_dir():
                bases = [direct_path]
            else:
                # Search for the directory within temporal/ using glob
                matching_dirs = list(temporal_base.rglob(clean_path))
                matching_dirs = [d for d in matching_dirs if d.is_dir()]
                
                if not matching_dirs:
                    print(f"Directory {dir_path} not found")
                    return
                
                # Use all matching directories
                bases = matching_dirs
    
    # Collect matches from all base directories (as relative paths to repo_path)
    all_matches = []
    repo_base = Path(REPO_PATH)
    
    for base in bases:
        if not base.is_dir():
            continue
        matches = list(base.rglob(file_name))
        matches = [p for p in matches if p.is_file()]
        
        # Convert to relative paths from repo_path
        for match in matches:
            try:
                relative_match = str(match.relative_to(repo_base))
                all_matches.append(relative_match)
            except ValueError:
                # If can't make relative, use absolute path
                all_matches.append(str(match))
    
    if not all_matches:
        # Include dir_path in message if it's meaningful (not ".")
        if dir_path and dir_path != ".":
            return f'No matches found for "{file_name}" in "{dir_path}"'
        else:
            return f'No matches found for "{file_name}"'
    
    # Format and return matches
    # If more than 10 matches, only show file paths (no skeletons)
    output_string = ""
    show_skeleton = len(all_matches) <= 10
    
    for m in all_matches:
        output_string += f"File path: {m}\n"
        
        if show_skeleton:
            skeleton = _get_file_skeleton(repo_base / m)
            if skeleton:
                output_string += f"Content (skeleton):\n{skeleton}\n"
        
        output_string += "\n"
    
    return output_string.strip()