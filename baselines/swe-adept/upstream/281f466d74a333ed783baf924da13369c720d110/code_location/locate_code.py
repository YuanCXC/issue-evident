import json
import os
import shutil
import argparse
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# process code repo
from build_code_tree.download_repo import download_repo
from build_code_tree.chunking import code_tree

# Import the agent and its helper functions
from code_location_agent import CodeLocationAgent, load_agent_config, load_tool_definitions


def get_model_temperature(model: str) -> float:
    """Get appropriate temperature for the model."""
    # GPT-5 series models use temperature 1.0
    if "gpt-5" in model.lower():
        return 1.0
    # Default temperature for other models
    return 0.1


def create_agent(model: str, agent_config_file: str, tool_def_file: str, temperature: float = None, enable_caching: bool = True):
    """Create a code location agent with optional prompt caching support."""
    prompt_template = load_agent_config(agent_config_file)
    tools = load_tool_definitions(tool_def_file)
    
    # Use model-specific temperature if not explicitly provided
    if temperature is None:
        temperature = get_model_temperature(model)
    
    return CodeLocationAgent(
        model=model,
        tools=tools,
        prompt_template=prompt_template,
        temperature=temperature,
        enable_caching=enable_caching
    )


def find_entry_by_instance_id(test_data: list, instance_id: str) -> dict | None:
    """Find entry in test_data by its instance_id.
    
    Args:
        test_data: List of test data entries
        instance_id: The unique instance identifier (e.g., 'django__django-11001')
        
    Returns:
        The entry dict if found, None otherwise
    """
    for entry in test_data:
        if entry.get('instance_id') == instance_id:
            return entry
    return None


def is_output_complete(output_dir: str) -> bool:
    """Check if code_location.json exists and is not empty."""
    result_file = os.path.join(output_dir, "code_location.json")
    if not os.path.exists(result_file):
        return False
    
    # Check if file is not empty and contains valid JSON
    try:
        with open(result_file, 'r', encoding='utf-8') as f:
            content = f.read().strip()
            if not content:
                return False
            data = json.loads(content)
            # Check if it's not an empty dict/list
            if not data:
                return False
            return True
    except (json.JSONDecodeError, IOError):
        return False


if __name__ == "__main__":
    # Parse command-line arguments
    parser = argparse.ArgumentParser(description="Code Location Agent - Find relevant code for issues")
    parser.add_argument(
        "--model",
        type=str,
        default="claude-sonnet-4-5-20250929",
        help="Model to use (e.g., claude-sonnet-4-5-20250929)"
    )
    parser.add_argument(
        "--test_data_path",
        type=str,
        default="code_location/swe_bench_lite_test.json",
        help="Path to the test data JSON file (swe_bench_lite_test.json, swe_bench_pro_test_python.json)"
    )
    parser.add_argument(
        "--instance_id",
        type=str,
        required=True,
        help="Instance ID to process (e.g., 'django__django-11001')"
    )
    args = parser.parse_args()

    # Load test data
    test_data = json.load(open(args.test_data_path, 'r', encoding='utf-8'))
    
    # Find entry by instance_id
    entry = find_entry_by_instance_id(test_data, args.instance_id)
    if entry is None:
        print(f"ERROR: Instance ID '{args.instance_id}' not found in test data")
        exit(1)
    
    print(f"Model: {args.model}")
    print(f"Instance ID: {args.instance_id}")

    # Create output directory structure using instance_id
    # output_dir = os.path.join("code_location/code_location_output", args.instance_id)
    data_path = args.test_data_path.lower().split('/')[-1].split('.')[0]
    output_dir = os.path.join("code_location/code_location_output", data_path, args.model, args.instance_id)
    
    # Check if we should skip (if output already exists and is not empty)
    if is_output_complete(output_dir):
        print(f"\n{'='*60}")
        print(f"Skipping {args.instance_id}: code_location.json already exists and is not empty")
        print(f"{'='*60}")
        exit(0)

    # Create agent
    agent = create_agent(
        model=args.model,
        agent_config_file="code_location/code_location_agent_config.yaml",
        tool_def_file="code_location/tools/tool_definitions.yaml",
    )

    repo = entry.get('repo', '')
    base_commit = entry.get('base_commit', '')
    temporal_dir = "code_location/temporal"
    os.makedirs(temporal_dir, exist_ok=True)
    os.makedirs(output_dir, exist_ok=True)

    repo_name = entry["repo"].split("/")[-1]
    # Use instance_id for target_path to avoid multi-processing conflicts
    target_path = os.path.join(temporal_dir, args.instance_id)

    print(f"{'='*60}")
    print(f"Downloading Repository: {repo} (instance: {args.instance_id})")
    print(f"{'='*60}")

    # absolute repo path
    repo_path = download_repo(entry["repo"], entry["base_commit"], target_path)
    print(f"Repository downloaded to: {repo_path}")

    # Call code_graph to chunk the repository
    print(f"\n{'='*60}")
    print(f"Building code tree: {repo}")
    print(f"{'='*60}")
    # dir_name includes idx (e.g., django_100) since target_path is {repo_name}_{idx}
    dir_name = Path(repo_path).name
    chunks_file = os.path.abspath(os.path.join(temporal_dir, f"{dir_name}_chunks.json"))
    code_tree(repo_path, chunks_file)
        
    # Get issue description
    issue_description = f"{entry['problem_statement']}"
    
    print(f"\n{'='*60}")
    print(f"Processing Repository: {repo_name} (instance: {args.instance_id})")
    print(f"{'='*60}")
    
    # Define log file path
    log_file = os.path.join(output_dir, "code_location_log.txt")
    
    result = agent.search(
        repo_name=repo_name,
        repo_path=repo_path,
        chunks_file=chunks_file,
        issue_description=issue_description,
        max_iterations=20,
        log_file=log_file
    )

    # Save result to code_location.json
    result_file = os.path.join(output_dir, "code_location.json")
    with open(result_file, 'w', encoding='utf-8') as f:
        json.dump(result, f, indent=2)
    
    print(f"\n{'='*60}")
    print(f"Results saved to: {output_dir}/")
    print(f"  - code_location.json")
    print(f"  - code_location_log.txt")
    print(f"{'='*60}")

    # Clean up: Delete only this instance's files to free storage
    # Don't delete the entire temporal_dir as other instances may be using it (multiprocessing)
    print(f"\n{'='*60}")
    print(f"Cleaning up instance: {args.instance_id}")
    print(f"{'='*60}")
    
    # Delete instance-specific repo directory
    if os.path.exists(target_path):
        shutil.rmtree(target_path)
        print(f"✓ Deleted repo directory: {target_path}")
    
    # Delete instance-specific chunks file
    if os.path.exists(chunks_file):
        os.remove(chunks_file)
        print(f"✓ Deleted chunks file: {chunks_file}")