from __future__ import annotations

import ast
import os
import re
import json
from pathlib import Path
from collections import defaultdict
from typing import Dict, List, Optional, Set, Tuple, Any, Union
from dataclasses import dataclass, asdict

# Tree-sitter imports
try:
    from tree_sitter_language_pack import get_language, get_parser
    from tree_sitter import Query, Node, Parser
except ImportError:
    from tree_sitter_languages import get_language
    from tree_sitter import Parser, Query, Node
    def get_parser(lang_name: str):
        lang = get_language(lang_name)
        p = Parser()
        p.set_language(lang)
        return p


@dataclass
class CodeChunk:
    """Represents a code chunk with metadata."""
    chunk_type: str  # 'function', 'class', or 'code_chunk'
    name: str  # function/class name or 'code_chunk_N'
    content: str  # the actual code content
    start_line: int
    end_line: int
    base_directory: str
    relative_file_path: str
    child_functions: List[str]  # user-defined functions in format "filename.py:function_name"
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert CodeChunk to dictionary for JSON serialization."""
        return asdict(self)
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'CodeChunk':
        """Create CodeChunk from dictionary."""
        return cls(**data)


class CodeChunker:
    """Main class for performing code chunking."""
    
    # Dynamically build set of built-in method names from Python standard types
    # This avoids hardcoding and automatically reflects the Python version being used
    @staticmethod
    def _get_builtin_method_names() -> Set[str]:
        """Get method names from Python built-in types (dict, list, set, str, etc.)."""
        builtin_types = [dict, list, set, frozenset, str, tuple, bytes, bytearray, int, float, complex, bool, type, object]
        builtin_methods = set()
        for t in builtin_types:
            for name in dir(t):
                # Skip dunder methods
                if not name.startswith('_'):
                    builtin_methods.add(name)
        return builtin_methods
    
    # Cache built-in methods (computed once at class definition time)
    BUILTIN_METHOD_NAMES = _get_builtin_method_names.__func__()
    
    # Supported file extensions
    SUPPORTED_EXTENSIONS = {'.py', '.java', '.c', '.cpp', '.h', '.hpp'}
    
    # Map extensions to tree-sitter language names
    EXT_TO_LANG = {
        '.py': 'python',
        '.java': 'java',
        '.c': 'c',
        '.cpp': 'cpp',
        '.h': 'c',  # treat .h as C
        '.hpp': 'cpp'
    }
    
    # Tree-sitter queries for extracting definitions
    DEFINITION_QUERIES = {
        'python': """
            (decorated_definition
                (function_definition name: (identifier) @name.definition) @definition)
            (decorated_definition
                (class_definition name: (identifier) @name.definition) @definition)
            (function_definition name: (identifier) @name.definition) @definition
            (class_definition name: (identifier) @name.definition) @definition
        """,
        'java': """
            (class_declaration name: (identifier) @name.definition) @definition
            (interface_declaration name: (identifier) @name.definition) @definition
            (enum_declaration name: (identifier) @name.definition) @definition
            (method_declaration name: (identifier) @name.definition) @definition
            (constructor_declaration name: (identifier) @name.definition) @definition
        """,
        'c': """
            (function_definition
                declarator: (function_declarator
                    declarator: (identifier) @name.definition)) @definition
            (struct_specifier name: (type_identifier) @name.definition) @definition
            (enum_specifier name: (type_identifier) @name.definition) @definition
            (union_specifier name: (type_identifier) @name.definition) @definition
        """,
        'cpp': """
            (function_definition
                declarator: (function_declarator
                    declarator: (identifier) @name.definition)) @definition
            (class_specifier name: (type_identifier) @name.definition) @definition
            (struct_specifier name: (type_identifier) @name.definition) @definition
            (enum_specifier name: (type_identifier) @name.definition) @definition
            (union_specifier name: (type_identifier) @name.definition) @definition
            (namespace_definition name: (identifier) @name.definition) @definition
        """
    }
    
    # Queries for finding function calls
    FUNCTION_CALL_QUERIES = {
        'python': """
            (call function: (identifier) @function.call)
            (call function: (attribute attribute: (identifier) @function.call))
        """,
        'java': """
            (method_invocation name: (identifier) @function.call)
            (method_invocation object: (_) name: (identifier) @function.call)
        """,
        'c': """
            (call_expression function: (identifier) @function.call)
        """,
        'cpp': """
            (call_expression function: (identifier) @function.call)
            (call_expression function: (qualified_identifier name: (identifier) @function.call))
        """
    }
    
    
    def __init__(self, base_directory: str = None):
        """Initialize the code chunker."""
        self.base_directory = base_directory or os.getcwd()
        self._parsers: Dict[str, Parser] = {}
        self._definition_queries: Dict[str, Query] = {}
        self._call_queries: Dict[str, Query] = {}
        self._project_functions: Optional[Dict[str, List[str]]] = None  # Cache for function_name -> list of "file:function"
        self._file_imports_cache: Dict[str, Dict[str, str]] = {}  # Cache: file -> {name_or_alias -> "file:entity"}
        self._file_same_file_funcs: Dict[str, Set[str]] = {}  # Cache: file -> set of function names defined in same file
    
    def _get_parser_and_queries(self, language: str) -> Tuple[Parser, Query, Query]:
        """Get or create parser and queries for a language."""
        if language not in self._parsers:
            try:
                # Use the same approach as tree_sitter_utils.py
                try:
                    # Try the newer API first
                    parser = get_parser(language)
                    lang = get_language(language)
                except:
                    # Fallback to older API
                    lang = get_language(language)
                    parser = Parser()
                    parser.set_language(lang)
                
                self._parsers[language] = parser
                
                # Create definition query
                def_query_text = self.DEFINITION_QUERIES.get(language, "")
                if def_query_text:
                    self._definition_queries[language] = Query(lang, def_query_text)
                
                # Create function call query
                call_query_text = self.FUNCTION_CALL_QUERIES.get(language, "")
                if call_query_text:
                    self._call_queries[language] = Query(lang, call_query_text)
                    
            except Exception as e:
                raise RuntimeError(f"Failed to initialize parser for {language}: {e}")
        
        return (
            self._parsers[language],
            self._definition_queries.get(language),
            self._call_queries.get(language)
        )
    
    def _find_python_imports(self, file_path: str, content: str = None) -> List[Dict[str, Any]]:
        """Extract import statements from a Python file (similar to build_graph.py find_imports).
        
        Returns a list of import info dicts with:
        - type: 'import' or 'from'
        - module: the module name
        - alias: alias name (for 'import' type)
        - entities: list of {name, alias} (for 'from' type)
        """
        if content is None:
            try:
                with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                    content = f.read()
            except Exception:
                return []
        
        try:
            tree = ast.parse(content, filename=file_path)
        except SyntaxError:
            return []
        
        imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append({
                        "type": "import",
                        "module": alias.name,
                        "alias": alias.asname
                    })
            elif isinstance(node, ast.ImportFrom):
                import_entities = []
                for alias in node.names:
                    if alias.name == '*':
                        import_entities = [{'name': '*', 'alias': None}]
                        break
                    else:
                        import_entities.append({
                            "name": alias.name,
                            "alias": alias.asname
                        })
                
                # Calculate module name for relative imports
                if node.level == 0:
                    module_name = node.module or ''
                else:
                    # Relative import
                    rel_path = os.path.relpath(file_path, self.base_directory)
                    package_parts = rel_path.split(os.sep)
                    
                    if len(package_parts) >= node.level:
                        package_parts = package_parts[:-node.level]
                    else:
                        package_parts = []
                    
                    if node.module:
                        module_name = '.'.join(package_parts + [node.module])
                    else:
                        module_name = '.'.join(package_parts)
                
                imports.append({
                    "type": "from",
                    "module": module_name,
                    "entities": import_entities
                })
        
        return imports
    
    def _resolve_module_path(self, module_name: str) -> Optional[str]:
        """Resolve a module name to a file path in the project.
        
        Returns the relative file path if found, or None if not found.
        """
        if not module_name:
            return None
            
        # Try to resolve as a .py file
        module_path = os.path.join(self.base_directory, module_name.replace('.', '/') + '.py')
        if os.path.isfile(module_path):
            return os.path.relpath(module_path, self.base_directory)
        
        # Try to resolve as a package (__init__.py)
        init_path = os.path.join(self.base_directory, module_name.replace('.', '/'), '__init__.py')
        if os.path.isfile(init_path):
            return os.path.relpath(init_path, self.base_directory)
        
        return None
    
    def _build_file_accessible_functions(self, file_rel_path: str, file_content: str,
                                         project_functions: Dict[str, List[str]]) -> Tuple[Dict[str, str], Dict[str, str]]:
        """Build maps of accessible functions and imported modules for a given file.
        
        Returns:
        - accessible: dict mapping function_name (or alias) -> "file:function" location
          for directly accessible functions (same file + `from X import Y`)
        - module_imports: dict mapping module_alias -> module_file_path
          for imported modules (to resolve `module.function()` calls)
        
        Similar to build_graph.py's find_all_possible_callee() approach.
        """
        if file_rel_path in self._file_imports_cache:
            return self._file_imports_cache[file_rel_path]
        
        accessible = {}
        module_imports = {}  # Maps module alias to module file path
        
        # 1. Add same-file functions (highest priority)
        file_path = os.path.join(self.base_directory, file_rel_path)
        for func_name, locations in project_functions.items():
            for location in locations:
                # Check if this function is defined in the same file
                loc_file = location.split(':')[0]
                if loc_file == file_rel_path:
                    accessible[func_name] = location
        
        # 2. Process imports to find accessible external functions
        imports = self._find_python_imports(file_path, file_content)
        
        for imp in imports:
            if imp['type'] == 'import':
                # Handle 'import module' or 'import module as alias'
                module_name = imp['module']
                module_alias = imp['alias'] or module_name.split('.')[-1]  # Use last part if no alias
                module_path = self._resolve_module_path(module_name)
                if module_path:
                    # Track this module for module.function() style calls
                    module_imports[module_alias] = module_path
                    
            elif imp['type'] == 'from':
                # Handle 'from module import entity' statements
                module_name = imp['module']
                entities = imp.get('entities', [])
                
                if len(entities) == 1 and entities[0]['name'] == '*':
                    # Handle 'from module import *'
                    module_path = self._resolve_module_path(module_name)
                    if module_path:
                        # Add all functions from this module
                        for func_name, locations in project_functions.items():
                            for location in locations:
                                loc_file = location.split(':')[0]
                                if loc_file == module_path:
                                    if func_name not in accessible:  # Don't override same-file
                                        accessible[func_name] = location
                    continue
                
                for entity in entities:
                    entity_name = entity['name']
                    entity_alias = entity.get('alias')
                    
                    # Try to find this entity in project functions
                    # First, try as "module.entity" (submodule)
                    entity_module_name = f"{module_name}.{entity_name}"
                    entity_module_path = self._resolve_module_path(entity_module_name)
                    
                    if entity_module_path:
                        # Entity is a submodule - track it for module.function() calls
                        access_name = entity_alias or entity_name
                        module_imports[access_name] = entity_module_path
                    else:
                        # Entity might be a function/class inside the module
                        module_path = self._resolve_module_path(module_name)
                        if module_path:
                            # Look for this entity in the module
                            if entity_name in project_functions:
                                for location in project_functions[entity_name]:
                                    loc_file = location.split(':')[0]
                                    if loc_file == module_path:
                                        access_name = entity_alias or entity_name
                                        if access_name not in accessible:
                                            accessible[access_name] = location
                                        break
        
        # Cache the result
        result = (accessible, module_imports)
        self._file_imports_cache[file_rel_path] = result
        return result
    
    def _extract_user_defined_functions(self, text: str, language: str,
                                       defined_functions: Dict[str, List[str]],
                                       file_rel_path: str = None,
                                       file_content: str = None) -> List[str]:
        """Extract all user-defined function calls from text in format 'filename:function_name'.
        
        For Python files, uses import-based resolution to only include functions that are
        actually accessible from this file (same file or imported).
        """
        try:
            parser, _, _ = self._get_parser_and_queries(language)
            tree = parser.parse(bytes(text, 'utf-8'))
            
            user_functions = []
            seen_functions = set()  # Track to avoid duplicates
            
            # For Python, build accessible functions map based on imports
            accessible_functions = None
            module_imports = None
            if language == 'python' and file_rel_path and file_content:
                accessible_functions, module_imports = self._build_file_accessible_functions(
                    file_rel_path, file_content, defined_functions
                )
            
            def walk_for_calls(node):
                """Walk tree to find function calls."""
                call_types = {
                    'python': ['call'],
                    'java': ['method_invocation'],
                    'c': ['call_expression'],
                    'cpp': ['call_expression']
                }
                
                target_call_types = call_types.get(language, [])
                
                if node.type in target_call_types:
                    call_info = self._extract_call_info(node, text, language)
                    if call_info:
                        module_name, func_name = call_info
                        
                        # For Python with import resolution
                        if accessible_functions is not None and module_imports is not None:
                            if module_name == '__self__':
                                # Method call on self/cls - may call inherited methods
                                # First, check if it's defined in the same file
                                if func_name in accessible_functions:
                                    location = accessible_functions[func_name]
                                    if location not in seen_functions:
                                        seen_functions.add(location)
                                        user_functions.append(location)
                                # Fall back to project-wide lookup for inherited methods
                                # Skip built-in method names to avoid false matches
                                elif func_name not in self.BUILTIN_METHOD_NAMES and func_name in defined_functions:
                                    for location in defined_functions[func_name]:
                                        if location not in seen_functions:
                                            seen_functions.add(location)
                                            user_functions.append(location)
                            elif module_name == '__unknown__':
                                # Complex expression like foo().bar() - only same-file lookup
                                # No project-wide fallback since we don't know the receiver type
                                if func_name in accessible_functions:
                                    location = accessible_functions[func_name]
                                    if location not in seen_functions:
                                        seen_functions.add(location)
                                        user_functions.append(location)
                            elif module_name:
                                # Module-based call like groups.TableGroups()
                                if module_name in module_imports:
                                    module_file = module_imports[module_name]
                                    # Look for func_name in that module
                                    if func_name in defined_functions:
                                        for location in defined_functions[func_name]:
                                            loc_file = location.split(':')[0]
                                            if loc_file == module_file:
                                                if location not in seen_functions:
                                                    seen_functions.add(location)
                                                    user_functions.append(location)
                                                break
                            else:
                                # Direct call like func()
                                if func_name in accessible_functions:
                                    location = accessible_functions[func_name]
                                    if location not in seen_functions:
                                        seen_functions.add(location)
                                        user_functions.append(location)
                        # Fallback for non-Python or when file context not available
                        elif func_name in defined_functions:
                            # Add all locations where this function is defined
                            for location in defined_functions[func_name]:
                                if location not in seen_functions:
                                    seen_functions.add(location)
                                    user_functions.append(location)
                
                # Recursively process children
                for child in node.children:
                    walk_for_calls(child)
            
            walk_for_calls(tree.root_node)
            return user_functions
            
        except Exception:
            return []
    
    def _extract_call_info(self, call_node, text: str, language: str) -> Optional[Tuple[Optional[str], str]]:
        """Extract module name and function name from a call node.
        
        Since we're inside a 'call' AST node, we know the attribute being accessed
        is definitely a function call (has parentheses), not a variable access.
        
        Returns (module_name, func_name) tuple.
        - For direct calls like func(): returns (None, 'func')
        - For attribute calls like module.func(): returns ('module', 'func')
        - For self.method() or cls.method(): returns ('__self__', 'method')
          These may call inherited methods, so project-wide fallback is allowed.
        - For complex expressions like foo().bar(): returns ('__unknown__', 'method')
          These should NOT do project-wide fallback (we don't know the receiver type).
        """
        if language == 'python':
            if call_node.type == 'call':
                for child in call_node.children:
                    if child.type == 'identifier':
                        # Direct function call like func()
                        return (None, text[child.start_byte:child.end_byte])
                    elif child.type == 'attribute':
                        # For method calls like obj.method() or module.func()
                        # Since we're in a 'call' node, we know the attribute IS a function call
                        # (has parentheses), not a variable access
                        
                        # Extract the method/function name (rightmost identifier in the attribute)
                        attr_name = self._get_attribute_name(child, text)
                        if not attr_name:
                            return None
                        
                        # Get the base object if it's a simple identifier
                        base_obj = self._get_attribute_base(child, text)
                        
                        if base_obj in ('self', 'cls'):
                            # Method call on self/cls - may call inherited methods
                            # Use '__self__' marker to allow project-wide fallback
                            return ('__self__', attr_name)
                        elif base_obj:
                            # Simple identifier base - could be:
                            # - A module import like `groups.TableGroups()`
                            # - A local variable like `obj.method()`
                            # Return the base name so the caller can check if it's a known module
                            return (base_obj, attr_name)
                        else:
                            # Complex expression like foo().bar() or arr[0].method()
                            # We don't know the receiver type, so NO project-wide fallback
                            # Use '__unknown__' marker to indicate only same-file lookup
                            return ('__unknown__', attr_name)
        
        elif language == 'java':
            if call_node.type == 'method_invocation':
                # For Java, get the method name (last identifier)
                last_identifier = None
                for child in call_node.children:
                    if child.type == 'identifier':
                        last_identifier = text[child.start_byte:child.end_byte]
                if last_identifier:
                    return (None, last_identifier)
        
        elif language in ['c', 'cpp']:
            if call_node.type == 'call_expression':
                for child in call_node.children:
                    if child.type == 'identifier':
                        return (None, text[child.start_byte:child.end_byte])
        
        return None
    
    def _get_attribute_name(self, attr_node, text: str) -> Optional[str]:
        """Get the attribute name (rightmost identifier) from an attribute node.
        
        For `a.b.c`, returns 'c'.
        For `a.b`, returns 'b'.
        """
        # The attribute node has children: the base and the attribute name
        # The last identifier child is the attribute name
        last_identifier = None
        for child in attr_node.children:
            if child.type == 'identifier':
                last_identifier = text[child.start_byte:child.end_byte]
            elif child.type == 'attribute':
                # Recursively get the last identifier from nested attributes
                nested_name = self._get_attribute_name(child, text)
                if nested_name:
                    # The outer attribute's identifier comes after nested ones
                    pass
        return last_identifier
    
    def _get_attribute_base(self, attr_node, text: str) -> Optional[str]:
        """Get the base object (leftmost identifier) from an attribute node.
        
        For `a.b.c`, returns 'a'.
        For `a.b`, returns 'a'.
        Returns None if base is a complex expression (like a function call result).
        
        In tree-sitter Python, an attribute node's first child is the object/value,
        not the attribute name. We only check the first child to avoid returning
        the attribute identifier itself.
        """
        if not attr_node.children:
            return None
        
        # The first child of an attribute node is the object/value being accessed
        first_child = attr_node.children[0]
        
        if first_child.type == 'identifier':
            return text[first_child.start_byte:first_child.end_byte]
        elif first_child.type == 'attribute':
            # Recursively get the base from nested attributes
            return self._get_attribute_base(first_child, text)
        
        # If first child is a call, subscript, or other complex expression, return None
        # This indicates the base is not a simple identifier (e.g., foo().bar)
        return None
    
    def _get_all_defined_functions(self, file_path: str, text: str, language: str) -> Set[str]:
        """Get all function/class names defined in the file."""
        try:
            parser, _, _ = self._get_parser_and_queries(language)
            tree = parser.parse(bytes(text, 'utf-8'))
            
            defined_names = set()
            
            def walk_for_names(node):
                """Walk tree to find all definition names."""
                node_types = {
                    'python': ['function_definition', 'class_definition', 'decorated_definition'],
                    'java': ['class_declaration', 'interface_declaration', 'enum_declaration',
                            'method_declaration', 'constructor_declaration'],
                    'c': ['function_definition', 'struct_specifier', 'enum_specifier', 'union_specifier'],
                    'cpp': ['function_definition', 'class_specifier', 'struct_specifier',
                           'enum_specifier', 'union_specifier', 'namespace_definition']
                }
                
                target_types = node_types.get(language, [])
                
                if node.type in target_types:
                    name = self._extract_definition_name(node, text, language)
                    if name:
                        defined_names.add(name)
                
                # Recursively process children
                for child in node.children:
                    walk_for_names(child)
            
            walk_for_names(tree.root_node)
            return defined_names
            
        except Exception:
            return set()
    
    def _get_project_wide_functions(self) -> Dict[str, List[str]]:
        """Get all user-defined function names across the entire project.
        Returns a dict mapping function_name -> list of 'filename:function_name' strings.
        """
        if self._project_functions is not None:
            return self._project_functions
        
        project_functions = defaultdict(list)
        base_path = Path(self.base_directory)
        
        try:
            # Scan all supported files in the project
            for ext in self.SUPPORTED_EXTENSIONS:
                pattern = f"**/*{ext}"
                for file_path in base_path.glob(pattern):
                    if file_path.is_file():
                        try:
                            language = self.EXT_TO_LANG[ext]
                            with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                                content = f.read()
                            
                            base_dir = str(Path(self.base_directory).resolve())
                            rel_path = str(file_path.relative_to(base_dir))
                            
                            file_functions = self._get_all_defined_functions(str(file_path), content, language)
                            # Filter out invalid function names
                            valid_functions = self._filter_valid_function_names(file_functions)
                            
                            # Map function name to "filename:function_name"
                            for func_name in valid_functions:
                                location = f"{rel_path}:{func_name}"
                                project_functions[func_name].append(location)
                        except Exception:
                            # Skip files that can't be processed
                            continue
        
        except Exception:
            pass
        
        # Cache the result (convert to regular dict)
        self._project_functions = dict(project_functions)
        return self._project_functions
    
    def _filter_valid_function_names(self, function_names: Set[str]) -> Set[str]:
        """Filter out invalid function names that are artifacts from parsing."""
        valid_functions = set()
        
        for name in function_names:
            # Skip if name is None or empty
            if not name:
                continue
                
            # Skip names that are too long (likely partial text)
            if len(name) > 50:
                continue
                
            # Skip names with invalid characters (spaces, newlines, syntax chars)
            if any(char in name for char in [' ', '\n', '\t', '(', ')', ':', '"', "'"]):
                continue
                
            # Skip names that don't start with letter or underscore
            if not (name[0].isalpha() or name[0] == '_'):
                continue
                
            # Skip names that aren't mostly alphanumeric + underscores
            clean_name = name.replace('_', '')
            if not clean_name.isalnum():
                continue
                
            # Skip very short names (likely artifacts)
            if len(name) < 2:
                continue
                
            valid_functions.add(name)
        
        return valid_functions
    
    def _extract_definitions(self, text: str, language: str) -> List[Tuple[str, int, int, str]]:
        """Extract function and class definitions with their spans."""
        try:
            parser, _, _ = self._get_parser_and_queries(language)
            tree = parser.parse(bytes(text, 'utf-8'))
            
            definitions = []
            processed_ranges = set()
            
            def walk_tree(node, skip_immediate_children=False):
                """Walk the tree to find definitions, avoiding duplicates from decorated definitions."""
                # Check if this node is a definition we care about
                node_types = {
                    'python': ['function_definition', 'class_definition', 'decorated_definition'],
                    'java': ['class_declaration', 'interface_declaration', 'enum_declaration',
                            'method_declaration', 'constructor_declaration'],
                    'c': ['function_definition', 'struct_specifier', 'enum_specifier', 'union_specifier'],
                    'cpp': ['function_definition', 'class_specifier', 'struct_specifier',
                           'enum_specifier', 'union_specifier', 'namespace_definition']
                }
                
                target_types = node_types.get(language, [])
                is_definition = node.type in target_types
                
                if is_definition and not skip_immediate_children:
                    # Extract definition
                    name = self._extract_definition_name(node, text, language)
                    if name:
                        start_line = node.start_point[0]
                        end_line = node.end_point[0]
                        
                        # Avoid duplicate ranges
                        range_key = (start_line, end_line)
                        if range_key not in processed_ranges:
                            processed_ranges.add(range_key)
                            
                            # Determine definition type
                            def_type = 'function'
                            if node.type in ['class_definition', 'class_declaration', 'class_specifier']:
                                def_type = 'class'
                            elif node.type in ['struct_specifier', 'enum_specifier', 'union_specifier',
                                              'interface_declaration', 'enum_declaration']:
                                def_type = 'class'  # treat as class-like
                            elif node.type == 'decorated_definition':
                                # For decorated definitions, check what type is inside
                                for child in node.children:
                                    if child.type == 'class_definition':
                                        def_type = 'class'
                                        break
                                    elif child.type == 'function_definition':
                                        def_type = 'function'
                                        break
                            
                            definitions.append((name, start_line, end_line, def_type))
                
                # Continue walking through children
                # Skip immediate children of decorated_definition to avoid duplicates
                skip_children = (node.type == 'decorated_definition')
                for child in node.children:
                    walk_tree(child, skip_children)
            
            walk_tree(tree.root_node)
            
            # Sort by start line
            definitions.sort(key=lambda x: x[1])
            return definitions
            
        except Exception:
            return []
    
    def _extract_definition_name(self, node, text: str, language: str) -> Optional[str]:
        """Extract the name from a definition node."""
        # For Python: handle both direct definitions and decorated definitions
        if language == 'python':
            if node.type == 'decorated_definition':
                # For decorated definitions, extract name using regex as tree-sitter has byte range issues
                node_text = text[node.start_byte:node.end_byte]
                # Look for class or function definition patterns
                import re
                class_match = re.search(r'class\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*[:(\[]', node_text)
                if class_match:
                    return class_match.group(1)
                func_match = re.search(r'def\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(', node_text)
                if func_match:
                    return func_match.group(1)
            elif node.type in ['function_definition', 'class_definition']:
                # Use regex extraction with expanded context due to tree-sitter byte range issues
                # Expand the range to get proper context around the definition
                context_start = max(0, node.start_byte - 10)
                context_end = min(len(text), node.start_byte + 200)  # Get enough for the signature
                context_text = text[context_start:context_end]
                
                import re
                if node.type == 'function_definition':
                    func_match = re.search(r'def\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(', context_text)
                    if func_match:
                        return func_match.group(1)
                elif node.type == 'class_definition':
                    class_match = re.search(r'class\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*[:(\[]', context_text)
                    if class_match:
                        return class_match.group(1)
                
                # Fallback to tree-sitter if regex fails
                for child in node.children:
                    if child.type == 'identifier':
                        name = text[child.start_byte:child.end_byte]
                        name = name.rstrip('(:')
                        if name and (name[0].isalpha() or name[0] == '_'):
                            return name
        
        # For Java: look for identifier child
        elif language == 'java':
            if node.type in ['class_declaration', 'interface_declaration', 'enum_declaration',
                           'method_declaration', 'constructor_declaration']:
                for child in node.children:
                    if child.type == 'identifier':
                        return text[child.start_byte:child.end_byte]
        
        # For C/C++: function definitions and struct/enum/union specifiers
        elif language in ['c', 'cpp']:
            if node.type == 'function_definition':
                # Navigate to function declarator -> identifier
                for child in node.children:
                    if child.type == 'function_declarator':
                        for subchild in child.children:
                            if subchild.type == 'identifier':
                                return text[subchild.start_byte:subchild.end_byte]
            elif node.type in ['struct_specifier', 'enum_specifier', 'union_specifier', 'class_specifier']:
                for child in node.children:
                    if child.type in ['type_identifier', 'identifier']:
                        return text[child.start_byte:child.end_byte]
        
        return None
    
    def _create_fixed_chunks(self, text: str, covered_lines: Set[int],
                            file_path: str, language: str, defined_functions: Dict[str, List[str]],
                            file_content: str = None) -> List[CodeChunk]:
        """Create 200-line chunks for code not covered by functions/classes."""
        lines = text.splitlines()
        chunks = []
        chunk_num = 1
        
        base_dir = str(Path(self.base_directory).resolve())
        rel_path = str(Path(file_path).relative_to(base_dir))
        
        # Use text as file_content if not provided
        if file_content is None:
            file_content = text
        
        # Find all gaps (intervals) between function/class definitions
        gaps = self._find_code_gaps(lines, covered_lines)
        
        # Process each gap separately
        for gap_start, gap_end in gaps:
            gap_content_lines = []  # All lines including comments
            gap_executable_count = 0  # Count for 200-line threshold
            gap_line_numbers = []
            
            # Extract all non-empty lines from this gap, but count only executable ones
            for i in range(gap_start, gap_end + 1):
                if i < len(lines):
                    line = lines[i]
                    line_stripped = line.strip()
                    
                    # Skip only empty lines
                    if line_stripped:
                        gap_content_lines.append(line)
                        gap_line_numbers.append(i)
                        
                        # Count executable lines for threshold
                        if self._is_executable_line(line_stripped, language):
                            gap_executable_count += 1
            
            # Skip gaps with no content
            if not gap_content_lines:
                continue
            
            # If gap has less than 200 executable lines, make it one chunk
            if gap_executable_count < 200:
                chunk_content = '\n'.join(gap_content_lines)
                child_functions = self._extract_user_defined_functions(
                    chunk_content, language, defined_functions,
                    file_rel_path=rel_path, file_content=file_content
                )
                
                chunk = CodeChunk(
                    chunk_type='code_chunk',
                    name=f'code_chunk_{chunk_num}',
                    content=chunk_content,
                    start_line=gap_line_numbers[0] + 1,  # 1-based
                    end_line=gap_line_numbers[-1] + 1,   # 1-based
                    base_directory=base_dir,
                    relative_file_path=rel_path,
                    child_functions=child_functions
                )
                chunks.append(chunk)
                chunk_num += 1
                
            else:
                # Split gap based on executable line count (but include comments in content)
                current_chunk = []
                current_line_numbers = []
                executable_count = 0
                
                for line, line_num in zip(gap_content_lines, gap_line_numbers):
                    current_chunk.append(line)
                    current_line_numbers.append(line_num)
                    
                    # Count executable lines
                    if self._is_executable_line(line.strip(), language):
                        executable_count += 1
                    
                    # Create chunk when we reach 200 executable lines
                    if executable_count >= 200:
                        chunk_content = '\n'.join(current_chunk)
                        child_functions = self._extract_user_defined_functions(
                            chunk_content, language, defined_functions,
                            file_rel_path=rel_path, file_content=file_content
                        )
                        
                        chunk = CodeChunk(
                            chunk_type='code_chunk',
                            name=f'code_chunk_{chunk_num}',
                            content=chunk_content,
                            start_line=current_line_numbers[0] + 1,  # 1-based
                            end_line=current_line_numbers[-1] + 1,   # 1-based
                            base_directory=base_dir,
                            relative_file_path=rel_path,
                            child_functions=child_functions
                        )
                        chunks.append(chunk)
                        chunk_num += 1
                        
                        # Reset for next chunk
                        current_chunk = []
                        current_line_numbers = []
                        executable_count = 0
                
                # Handle remaining lines in this gap
                if current_chunk:
                    chunk_content = '\n'.join(current_chunk)
                    child_functions = self._extract_user_defined_functions(
                        chunk_content, language, defined_functions,
                        file_rel_path=rel_path, file_content=file_content
                    )
                    
                    chunk = CodeChunk(
                        chunk_type='code_chunk',
                        name=f'code_chunk_{chunk_num}',
                        content=chunk_content,
                        start_line=current_line_numbers[0] + 1,  # 1-based
                        end_line=current_line_numbers[-1] + 1,   # 1-based
                        base_directory=base_dir,
                        relative_file_path=rel_path,
                        child_functions=child_functions
                    )
                    chunks.append(chunk)
                    chunk_num += 1
        
        return chunks
    
    def _find_code_gaps(self, lines: List[str], covered_lines: Set[int]) -> List[Tuple[int, int]]:
        """Find all gaps (intervals) between function/class definitions."""
        # Convert covered_lines to sorted list of ranges
        if not covered_lines:
            return [(0, len(lines) - 1)]
        
        covered_ranges = []
        sorted_lines = sorted(covered_lines)
        
        # Group consecutive covered lines into ranges
        range_start = sorted_lines[0]
        range_end = sorted_lines[0]
        
        for line_num in sorted_lines[1:]:
            if line_num == range_end + 1:
                range_end = line_num
            else:
                covered_ranges.append((range_start, range_end))
                range_start = line_num
                range_end = line_num
        
        covered_ranges.append((range_start, range_end))
        
        # Find gaps between covered ranges
        gaps = []
        
        # Gap before first covered range
        if covered_ranges[0][0] > 0:
            gaps.append((0, covered_ranges[0][0] - 1))
        
        # Gaps between covered ranges
        for i in range(len(covered_ranges) - 1):
            gap_start = covered_ranges[i][1] + 1
            gap_end = covered_ranges[i + 1][0] - 1
            if gap_start <= gap_end:
                gaps.append((gap_start, gap_end))
        
        # Gap after last covered range
        if covered_ranges[-1][1] < len(lines) - 1:
            gaps.append((covered_ranges[-1][1] + 1, len(lines) - 1))
        
        return gaps
    
    def _is_executable_line(self, line: str, language: str) -> bool:
        """Check if a line contains executable code (not empty, not just comments)."""
        if not line:
            return False
        
        # Language-specific comment patterns
        comment_patterns = {
            'python': ['#'],
            'java': ['//', '/*', '*/', '*'],
            'c': ['//', '/*', '*/', '*'],
            'cpp': ['//', '/*', '*/', '*']
        }
        
        patterns = comment_patterns.get(language, ['#', '//', '/*'])
        
        # Check if line starts with comment patterns
        for pattern in patterns:
            if line.startswith(pattern):
                return False
        
        # Additional checks for multi-line comments and docstrings
        if language == 'python':
            # Skip docstring lines
            if line.startswith('"""') or line.startswith("'''"):
                return False
            if line.endswith('"""') or line.endswith("'''"):
                return False
        
        # Line contains executable code
        return True
    
    def chunk_file(self, file_path: str) -> List[CodeChunk]:
        """Chunk a single file into functions, classes, and code chunks."""
        file_path = Path(file_path).resolve()
        
        # Check if file exists and has supported extension
        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")
        
        ext = file_path.suffix.lower()
        if ext not in self.SUPPORTED_EXTENSIONS:
            raise ValueError(f"Unsupported file extension: {ext}")
        
        language = self.EXT_TO_LANG[ext]
        
        try:
            # Read file content
            with open(file_path, 'r', encoding='utf-8', errors='replace') as f:
                text = f.read()
        except Exception as e:
            raise IOError(f"Failed to read file {file_path}: {e}")
        
        lines = text.splitlines()
        base_dir = str(Path(self.base_directory).resolve())
        rel_path = str(file_path.relative_to(base_dir))
        
        # Get all defined functions/classes for child function detection (project-wide)
        defined_functions = self._get_project_wide_functions()
        
        # Extract function and class definitions
        definitions = self._extract_definitions(text, language)
        
        chunks = []
        covered_lines = set()
        
        # Create chunks for each definition
        for name, start_line, end_line, def_type in definitions:
            # Extract content for this definition
            def_lines = lines[start_line:end_line + 1]
            def_content = '\n'.join(def_lines)
            
            # Track covered lines
            for line_num in range(start_line, end_line + 1):
                covered_lines.add(line_num)
            
            # Extract child functions (pass file context for import resolution)
            child_functions = self._extract_user_defined_functions(
                def_content, language, defined_functions,
                file_rel_path=rel_path, file_content=text
            )
            
            chunk = CodeChunk(
                chunk_type=def_type,
                name=name,
                content=def_content,
                start_line=start_line + 1,  # Convert to 1-based
                end_line=end_line + 1,      # Convert to 1-based
                base_directory=base_dir,
                relative_file_path=rel_path,
                child_functions=child_functions
            )
            chunks.append(chunk)
        
        # Create fixed chunks for remaining code
        code_chunks = self._create_fixed_chunks(text, covered_lines, str(file_path),
                                               language, defined_functions, file_content=text)
        chunks.extend(code_chunks)
        
        return chunks
    
    def chunk_directory(self, directory_path: str, recursive: bool = True) -> Dict[str, List[CodeChunk]]:
        """Chunk all supported files in a directory."""
        dir_path = Path(directory_path).resolve()
        
        if not dir_path.exists() or not dir_path.is_dir():
            raise ValueError(f"Directory not found: {dir_path}")
        
        results = {}
        
        # Find all supported files
        pattern = "**/*" if recursive else "*"
        for file_path in dir_path.glob(pattern):
            if file_path.is_file() and file_path.suffix.lower() in self.SUPPORTED_EXTENSIONS:
                try:
                    chunks = self.chunk_file(str(file_path))
                    rel_path = str(file_path.relative_to(self.base_directory))
                    results[rel_path] = chunks
                except Exception as e:
                    print(f"Warning: Failed to chunk {file_path}: {e}")
                    continue
        
        return results
    
    def save_chunks_to_json(self, chunks: List[CodeChunk], output_file: str, file_number: int = 1) -> None:
        """Save code chunks to a JSON file."""
        output_path = Path(output_file)
        
        # Create output directory if it doesn't exist
        output_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Convert chunks to dictionaries
        chunks_data = [chunk.to_dict() for chunk in chunks]
        
        # Add metadata
        output_data = {
            'metadata': {
                'total_chunks': len(chunks),
                'base_directory': self.base_directory,
                'chunk_types': list(set(chunk.chunk_type for chunk in chunks)),
                'file_number': file_number,
                'generated_at': str(Path().resolve()),  # Current working directory when generated
                'version': '1.0.0'
            },
            'chunks': chunks_data
        }
        
        try:
            with open(output_path, 'w', encoding='utf-8') as f:
                json.dump(output_data, f, indent=2, ensure_ascii=False)
            print(f"Successfully building code graph, saved {len(chunks)} nodes to {output_path}")
        except Exception as e:
            raise IOError(f"Failed to save nodes to {output_path}: {e}")
    
    def load_chunks_from_json(self, input_file: str) -> List[CodeChunk]:
        """Load code chunks from a JSON file."""
        input_path = Path(input_file)
        
        if not input_path.exists():
            raise FileNotFoundError(f"Input file not found: {input_path}")
        
        try:
            with open(input_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            # Extract chunks data
            chunks_data = data.get('chunks', [])
            chunks = [CodeChunk.from_dict(chunk_data) for chunk_data in chunks_data]
            
            print(f"Successfully loaded {len(chunks)} nodes from {input_path}")
            return chunks
            
        except Exception as e:
            raise IOError(f"Failed to load nodes from {input_path}: {e}")
    
    def chunk_directory_to_json(self, directory_path: str, output_file: str,
                               recursive: bool = True) -> str:
        """Chunk all files in a directory and save to JSON."""
        results = self.chunk_directory(directory_path, recursive)
        
        # Flatten all chunks from all files
        all_chunks = []
        for file_path, chunks in results.items():
            all_chunks.extend(chunks)
        
        self.save_chunks_to_json(all_chunks, output_file, file_number=len(results))


def code_tree(directory_path: str, output_file: str):
    chunker = CodeChunker(base_directory=directory_path) 
    chunker.chunk_directory_to_json(directory_path, output_file, recursive=True)