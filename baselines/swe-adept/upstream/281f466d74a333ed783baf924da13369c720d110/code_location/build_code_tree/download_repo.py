import os
import subprocess
from pathlib import Path

def download_repo(repo: str, base_commit: str, target_dir: str = None) -> str:
    """
    Download GitHub repository at specific commit.
    
    Args:
        repo: Repository in format "owner/repo" (e.g., "astropy/astropy")
        base_commit: Git commit hash
        target_dir: Target directory name (defaults to repo name)
    
    Returns:
        Path to downloaded repository
    """
    repo_name = repo.split("/")[-1]  # Extract repo name
    if target_dir is None:
        target_dir = repo_name
        
    repo_url = f"https://github.com/{repo}.git"
    
    # Clone and checkout specific commit
    commands = [
        f"git clone {repo_url} {target_dir}",
        f"cd {target_dir} && git checkout {base_commit}"
    ]
    
    for cmd in commands:
        print(f"Running: {cmd}")
        result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
        if result.returncode != 0:
            print(f"Error: {result.stderr}")
            raise RuntimeError(f"Command failed: {cmd}")
    
    return os.path.abspath(target_dir)

if __name__ == '__main__':
    repo = "astropy/astropy"
    base_commit = "d16bfe05a744909de4b27f5875fe0d4ed41ce607"
    target_dir = "temporal/astropy"
    download_repo(repo, base_commit, target_dir)
