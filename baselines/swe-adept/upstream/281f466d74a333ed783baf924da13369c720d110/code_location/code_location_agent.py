import json
import yaml
import logging
from pathlib import Path
from typing import Dict, List, Any
import litellm

# Import tool functions
from tools.find_file import find_file, set_repo_path
from tools.find_code_definition import find_code_definition, load_functions_from_json
from tools.find_code_content import find_code_content, load_code_chunks_from_json
from tools.find_child_function import find_child_function, load_child_functions_from_json
from tools.finish_search import finish_search

# Import utility functions
from code_location_utils import extract_code_location, format_code_content, parse_code_locations


def load_agent_config(config_file: str) -> dict:
    """Load agent configuration from YAML file."""
    with open(config_file, 'r', encoding='utf-8') as f:
        config = yaml.safe_load(f)
    return config['agent']['templates']


def load_tool_definitions(tool_def_file: str) -> list:
    """Load tool definitions from YAML file."""
    with open(tool_def_file, 'r', encoding='utf-8') as f:
        tool_defs = yaml.safe_load(f)
    return tool_defs['tools']


def execute_tool_call(tool_call):
    """Execute a tool call and return the result"""
    function_name = tool_call.function.name
    arguments = json.loads(tool_call.function.arguments)
    
    if function_name == "find_file":
        return find_file(**arguments)
    elif function_name == "find_code_definition":
        return find_code_definition(**arguments)
    elif function_name == "find_code_content":
        return find_code_content(**arguments)
    elif function_name == "find_child_function":
        return find_child_function(**arguments)
    elif function_name == "finish_search":
        return finish_search(**arguments)
    else:
        return f"Unknown function: {function_name}"


# Cache Control History Processor (directly from SWE-agent architecture)
# See: sweagent/agent/history_processors.py lines 46-68 and 261-302

def _get_content_text(entry: Dict[str, Any]) -> str:
    """Get text content from a message (matches SWE-agent exactly)."""
    if isinstance(entry["content"], str):
        return entry["content"]
    assert len(entry["content"]) == 1, "Expected single message in content"
    return entry["content"][0]["text"]


def _clear_cache_control(entry: Dict[str, Any]) -> None:
    """Clear cache control from a message (matches SWE-agent exactly)."""
    if isinstance(entry["content"], list):
        for item in entry["content"]:
            item.pop("cache_control", None)
    entry.pop("cache_control", None)


def _set_cache_control(entry: Dict[str, Any]) -> None:
    """Set cache control on a message (matches SWE-agent exactly)."""
    if not isinstance(entry["content"], list):
        entry["content"] = [
            {
                "type": "text",
                "text": _get_content_text(entry),
                "cache_control": {"type": "ephemeral"},
            }
        ]
    else:
        entry["content"][0]["cache_control"] = {"type": "ephemeral"}
    
    # Workaround for weird bug (from SWE-agent)
    if entry["role"] == "tool":
        entry["content"][0].pop("cache_control", None)
        entry["cache_control"] = {"type": "ephemeral"}


class CacheControlHistoryProcessor:
    """SWE-agent style cache control history processor.
    
    Adds manual cache control marks to the history.
    Use this when running with Anthropic Claude.
    """
    
    def __init__(self, last_n_messages: int = 2, last_n_messages_offset: int = 0,
                 tagged_roles: List[str] = None):
        """
        Args:
            last_n_messages: Add cache control to the last n user messages.
                            In most cases this should be set to 2 (caching for multi-turn conversations).
                            When resampling and running concurrent instances, you want to set it to 1.
                            If set to <= 0, any set cache control will be removed from all messages.
            last_n_messages_offset: E.g., set to 1 to start cache control after the second to last user message.
            tagged_roles: Only add cache control to messages with these roles.
        """
        self.last_n_messages = last_n_messages
        self.last_n_messages_offset = last_n_messages_offset
        self.tagged_roles = tagged_roles or ["user", "tool"]
    
    def __call__(self, history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Process message history following SWE-agent's exact pattern.
        
        Note: This modifies history entries in place (same as SWE-agent).
        """
        new_history = []
        n_tagged = 0
        for i_entry, entry in enumerate(reversed(history)):
            # Clear cache control from previous messages
            _clear_cache_control(entry)
            if (
                n_tagged < self.last_n_messages
                and entry["role"] in self.tagged_roles
                and i_entry >= self.last_n_messages_offset
            ):
                _set_cache_control(entry)
                n_tagged += 1
            new_history.append(entry)
        return list(reversed(new_history))


class CodeLocationAgent:
    def __init__(self, model: str, tools: list, prompt_template: dict, temperature: float = 0.1,
                 tool_trace: bool = True, enable_caching: bool = True):
        self.model = model
        self.tools = tools
        self.prompt_template = prompt_template
        self.temperature = temperature
        self.tool_trace = tool_trace
        self.enable_caching = enable_caching
        self.logger = None
        
        # Cache management (SWE-agent pattern)
        self.cache_processor = CacheControlHistoryProcessor(
            last_n_messages=2,  # Cache last 2 messages for multi-turn conversations
            tagged_roles=["user", "tool"]  # Cache user and tool messages
        )
        
        if enable_caching and tool_trace:
            print(f"✅ Prompt caching enabled for model: {model}")
    
    def search(self, repo_name: str, repo_path: str, chunks_file: str, issue_description: str, 
               max_iterations: int = 10, log_file: str = None) -> str:
        """Search for code locations using recursive exploration strategy with prompt caching."""
        # Reset tracking variables for this search
        self.total_api_calls = 0
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        self.total_cost = 0.0
        self.cache_creation_tokens = 0
        self.cache_read_tokens = 0
        
        # Set up logger for this search
        self.logger = None
        if log_file:
            self.logger = logging.getLogger(f"code_location_{id(self)}")
            self.logger.setLevel(logging.INFO)
            # Remove any existing handlers
            self.logger.handlers.clear()
            # Create file handler
            file_handler = logging.FileHandler(log_file, mode='w', encoding='utf-8')
            file_handler.setLevel(logging.INFO)
            # Create formatter without timestamp for cleaner logs
            formatter = logging.Formatter('%(message)s')
            file_handler.setFormatter(formatter)
            self.logger.addHandler(file_handler)
        
        # Set up repository path and load chunks
        set_repo_path(repo_path)
        load_functions_from_json(chunks_file)
        load_code_chunks_from_json(chunks_file)
        load_child_functions_from_json(chunks_file)
        
        # Format system template and instance template
        system_prompt = self.prompt_template['system_template']
        initial_user_message = self.prompt_template['instance_template']
        initial_user_message = initial_user_message.replace('{{repo_name}}', repo_name)
        initial_user_message = initial_user_message.replace('{{issue_description}}', issue_description)
        
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": initial_user_message}
        ]
        
        iteration = 0
        search_complete = False
        
        while iteration < max_iterations:
            # Apply SWE-agent style cache control processing
            if self.enable_caching:
                processed_messages = self.cache_processor(messages)
            else:
                processed_messages = messages
            
            # Make completion call with processed messages
            completion_params = {
                "model": self.model,
                "messages": processed_messages,
                "tools": self.tools,
                "tool_choice": "auto",
                "temperature": self.temperature
            }
            
            # Add headers for Claude (output-128k for extended output)
            if "claude" in self.model.lower():
                completion_params["extra_headers"] = {
                    "anthropic-beta": "output-128k-2025-02-19"
                }
            
            response = litellm.completion(**completion_params)
            
            # Track API call, tokens and cost (including cache metrics)
            self.total_api_calls += 1
            if hasattr(response, 'usage') and response.usage:
                self.total_input_tokens += response.usage.prompt_tokens or 0
                self.total_output_tokens += response.usage.completion_tokens or 0
                
                # Track cache metrics if available
                if hasattr(response.usage, 'cache_creation_input_tokens'):
                    self.cache_creation_tokens += response.usage.cache_creation_input_tokens or 0
                if hasattr(response.usage, 'cache_read_input_tokens'):
                    self.cache_read_tokens += response.usage.cache_read_input_tokens or 0
                    
            try:
                self.total_cost += litellm.completion_cost(completion_response=response)
            except Exception:
                pass  # Cost calculation may fail for some models
            
            assistant_message = response.choices[0].message
            # Always append assistant message to keep conversation history
            messages.append(assistant_message.model_dump())
            
            # Check if the model wants to call tools
            if hasattr(assistant_message, 'tool_calls') and assistant_message.tool_calls:
                if self.tool_trace:
                    if iteration > 0:
                        print()
                    print(f"\033[94m-----Step {iteration + 1}-----\033[0m")
                
                # Log step header
                if iteration > 0:
                    self._log("")
                self._log(f"-----Step {iteration + 1}-----")
                
                # Execute each tool call
                for tool_call in assistant_message.tool_calls:
                    function_name = tool_call.function.name
                    arguments = json.loads(tool_call.function.arguments)
                    
                    if self.tool_trace:
                        print(f"\033[1m\033[95m🤖 Calling tool: {function_name}\033[0m")
                        print(f"\033[92mArguments:\033[0m")
                        for key, value in arguments.items():
                            print(f"\033[92m'{key}': \033[1m'{value}'\033[0m")
                    
                    # Log tool call
                    self._log(f"🤖 Calling tool: {function_name}")
                    self._log("Arguments:")
                    for key, value in arguments.items():
                        self._log(f"'{key}': '{value}'")
                    
                    # Special handling for finish action
                    if function_name == "finish_search":
                        search_complete = True
                        # Execute the tool and get the result
                        tool_result = execute_tool_call(tool_call)
                        
                        if self.tool_trace:
                            print(f"\033[93mTool Result:\033[0m")
                            print(tool_result)
                            print()
                        
                        # Log tool result (without truncation)
                        self._log("Tool Result:")
                        self._log(str(tool_result))
                        self._log("")
                        
                        # Add tool result directly to messages (no template wrapping)
                        messages.append({
                            "role": "tool",
                            "content": str(tool_result),
                            "tool_call_id": tool_call.id
                        })
                        break  # Exit for loop after adding to messages
                    
                    # For non-finish tools: execute and add to messages
                    tool_result = execute_tool_call(tool_call)
                    
                    # Print tool result if tracing is enabled (with truncation for console)
                    if self.tool_trace:
                        print(f"\033[93mTool Result:\033[0m")
                        result_str = str(tool_result)
                        sections = result_str.split('\n\n')
                        
                        for i, section in enumerate(sections):
                            if i > 0:
                                print()
                            
                            lines = section.split('\n')
                            if len(lines) > 9:
                                first_lines = '\n'.join(lines[:9])
                                print(f"{first_lines}\n\033[90m[... {len(lines) - 9} more lines in this section]\033[0m")
                            else:
                                print(section)
                        print()
                    
                    # Log tool result (without truncation)
                    self._log("Tool Result:")
                    self._log(str(tool_result))
                    self._log("")
                    
                    # Add tool result to messages with next_step_template
                    observation = str(tool_result)
                    next_step_message = self.prompt_template['next_step_template']
                    next_step_message = next_step_message.replace('{{observation}}', observation)
                    
                    messages.append({
                        "role": "tool",
                        "content": next_step_message,
                        "tool_call_id": tool_call.id
                    })
                
                # If finish was called, exit the while loop immediately
                if search_complete:
                    if self.tool_trace:
                        print(f"✅ Search completed at iteration {iteration + 1}")
                    self._log(f"✅ Search completed at iteration {iteration + 1}")
                    break
                
                iteration += 1

            else:
                # No tool calls - remind agent to use tools
                if self.tool_trace:
                    print(f"🤖 No tool called. Reminding agent to use tools...")
                
                self._log("🤖 No tool called. Reminding agent to use tools...")
                
                # Add a reminder message to encourage tool usage
                messages.append({
                    "role": "user",
                    "content": "You must call at least one available tool to make progress."
                })
                iteration += 1
                continue  # Continue the loop instead of breaking
        
        # If max iterations reached without completion signal
        if iteration >= max_iterations and not search_complete:
            if self.tool_trace:
                print(f"🤖 Max iterations ({max_iterations}) reached.")
            self._log(f"🤖 Max iterations ({max_iterations}) reached.")
            
            # Add max iterations notification to agent's context
            messages.append({
                "role": "user",
                "content": f"NOTICE: Maximum search iterations ({max_iterations}) reached. The search phase is now ending. Please proceed with filtering based on the information gathered so far."
            })
        
        # Step 1: First-step Filtering (Location-Based Heuristics)
        first_filter_message = self.prompt_template['first_filter_template']
        messages.append({
            "role": "user",
            "content": first_filter_message
        })
        
        # Apply cache control for first filtering step
        if self.enable_caching:
            processed_messages = self.cache_processor(messages)
        else:
            processed_messages = messages
        
        completion_params = {
            "model": self.model,
            "messages": processed_messages,
            "tools": self.tools,
            "temperature": self.temperature
        }
        
        if "claude" in self.model.lower():
            completion_params["extra_headers"] = {
                "anthropic-beta": "output-128k-2025-02-19"
            }
        
        first_response = litellm.completion(**completion_params)
        
        # Track API call, tokens and cost
        self.total_api_calls += 1
        if hasattr(first_response, 'usage') and first_response.usage:
            self.total_input_tokens += first_response.usage.prompt_tokens or 0
            self.total_output_tokens += first_response.usage.completion_tokens or 0
            
            # Track cache metrics
            if hasattr(first_response.usage, 'cache_creation_input_tokens'):
                self.cache_creation_tokens += first_response.usage.cache_creation_input_tokens or 0
            if hasattr(first_response.usage, 'cache_read_input_tokens'):
                self.cache_read_tokens += first_response.usage.cache_read_input_tokens or 0
                
        try:
            self.total_cost += litellm.completion_cost(completion_response=first_response)
        except Exception:
            pass  # Cost calculation may fail for some models
        
        first_filtered_content = first_response.choices[0].message.content
        
        if self.tool_trace:
            print("\n" + "="*50)
            print("After first filtering:")
            print("="*50)
            print(extract_code_location(first_filtered_content))
        
        self._log("")
        self._log("="*50)
        self._log("After first filtering:")
        self._log("="*50)
        self._log(extract_code_location(first_filtered_content))
        
        # Step 2: Secondary Filtering (Content-Based Analysis)
        # Extract code locations and get actual content with proper formatting
        formatted_code = format_code_content(first_filtered_content, chunks_file)
        
        if formatted_code.strip():
            # Append the formatted code to continue the conversation
            second_filter_message = self.prompt_template['second_filter_template']
            second_filter_message = second_filter_message.replace('{{formatted_code}}', formatted_code)
            
            messages.append({
                "role": "user",
                "content": second_filter_message
            })
            
            # Apply cache control for second filtering step
            if self.enable_caching:
                processed_messages = self.cache_processor(messages)
            else:
                processed_messages = messages
            
            # Get refined response with actual code context
            completion_params = {
                "model": self.model,
                "messages": processed_messages,
                "tools": self.tools,
                "temperature": self.temperature
            }
            
            if "claude" in self.model.lower():
                completion_params["extra_headers"] = {
                    "anthropic-beta": "output-128k-2025-02-19"
                }
            
            second_response = litellm.completion(**completion_params)
            
            # Track API call, tokens and cost
            self.total_api_calls += 1
            if hasattr(second_response, 'usage') and second_response.usage:
                self.total_input_tokens += second_response.usage.prompt_tokens or 0
                self.total_output_tokens += second_response.usage.completion_tokens or 0
                
                # Track cache metrics
                if hasattr(second_response.usage, 'cache_creation_input_tokens'):
                    self.cache_creation_tokens += second_response.usage.cache_creation_input_tokens or 0
                if hasattr(second_response.usage, 'cache_read_input_tokens'):
                    self.cache_read_tokens += second_response.usage.cache_read_input_tokens or 0
                    
            try:
                self.total_cost += litellm.completion_cost(completion_response=second_response)
            except Exception:
                pass  # Cost calculation may fail for some models
            
            second_filtered_content = second_response.choices[0].message.content
            
            if self.tool_trace:
                print("\n" + "="*50)
                print("After secondary filtering:")
                print("="*50)
                print(extract_code_location(second_filtered_content))
            
            self._log("")
            self._log("="*50)
            self._log("After secondary filtering:")
            self._log("="*50)
            self._log(extract_code_location(second_filtered_content))
            
            # Extract final locations
            locations = parse_code_locations(second_filtered_content)
            
            if not locations and self.tool_trace:
                print("\n⚠️  Warning: No valid code locations were extracted after secondary filtering.")
            
            if not locations:
                self._log("\n⚠️  Warning: No valid code locations were extracted after secondary filtering.")
            
            # Write summary to log
            self._log_summary()
            
            return locations
        else:
            # If no formatted code available, return first filtered results
            if self.tool_trace:
                print("\n⚠️  Warning: No code content available for secondary filtering. Returning first filter results.")
            
            self._log("\n⚠️  Warning: No code content available for secondary filtering. Returning first filter results.")
            
            locations = parse_code_locations(first_filtered_content)
            
            # Write summary to log
            self._log_summary()
            
            return locations
    
    def _log(self, message: str):
        """Log a message to the file logger."""
        if self.logger:
            self.logger.info(message)
    
    def _log_summary(self):
        """Log the summary with API calls, tokens, cost, and cache metrics."""
        if self.logger:
            self.logger.info("")
            self.logger.info("="*50)
            self.logger.info("SUMMARY")
            self.logger.info("="*50)
            self.logger.info(f"Number of API Calls: {self.total_api_calls}")
            self.logger.info(f"Total Input Tokens: {self.total_input_tokens}")
            self.logger.info(f"Total Output Tokens: {self.total_output_tokens}")
            self.logger.info(f"Total Tokens: {self.total_input_tokens + self.total_output_tokens}")
            self.logger.info(f"Total Cost: ${self.total_cost:.3f}")
            
            # Add cache metrics if caching is enabled
            if self.enable_caching and (self.cache_creation_tokens > 0 or self.cache_read_tokens > 0):
                self.logger.info("")
                self.logger.info("CACHE METRICS")
                self.logger.info("-" * 20)
                self.logger.info(f"Cache Creation Tokens: {self.cache_creation_tokens}")
                self.logger.info(f"Cache Read Tokens: {self.cache_read_tokens}")
                self.logger.info(f"Cache Hit Rate: {(self.cache_read_tokens / (self.cache_creation_tokens + self.cache_read_tokens) * 100):.1f}%")
                
                # Estimate savings
                total_normal_tokens = self.total_input_tokens + self.cache_creation_tokens
                saved_tokens = self.cache_read_tokens * 0.9  # Cache reads are ~90% cheaper
                self.logger.info(f"Estimated Token Savings: {saved_tokens:.0f}")
                self.logger.info(f"Cache Efficiency: {(saved_tokens / total_normal_tokens * 100):.1f}%")
            
            # Close and remove handlers
            for handler in self.logger.handlers[:]:
                handler.close()
                self.logger.removeHandler(handler)

