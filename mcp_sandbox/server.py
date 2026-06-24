import os
import sys
import subprocess
from mcp.server.fastmcp import FastMCP

# Define base sandbox folder
SANDBOX_DIR = os.path.abspath(os.path.join(os.getcwd(), "sandbox"))

# Ensure sandbox folder exists
os.makedirs(SANDBOX_DIR, exist_ok=True)

# Initialize FastMCP Server
mcp = FastMCP("Sandbox")

def sanitize_path(path: str) -> str:
    """Resolves and validates path relative to sandbox directory."""
    # Strip any leading slashes or Windows drive letters
    clean_path = path.lstrip("/\\")
    
    # Check for path traversal attempts
    abs_path = os.path.abspath(os.path.join(SANDBOX_DIR, clean_path))
    if not abs_path.startswith(SANDBOX_DIR):
        raise ValueError(f"Access denied: path '{path}' resolves outside the sandbox root.")
    return abs_path

@mcp.tool()
def run_python(code: str) -> str:
    """Execute Python code in the sandbox environment. Returns standard output and standard error.
    
    Args:
        code: Inline python code to run.
    """
    temp_file = os.path.join(SANDBOX_DIR, ".temp_exec.py")
    try:
        with open(temp_file, "w", encoding="utf-8") as f:
            f.write(code)
        
        result = subprocess.run(
            [sys.executable, temp_file],
            capture_output=True,
            text=True,
            timeout=10,
            cwd=SANDBOX_DIR
        )
        output = result.stdout
        if result.stderr:
            if output:
                output += "\n"
            output += f"[stderr]\n{result.stderr}"
        return output if output else "[Execution finished with no output]"
    except subprocess.TimeoutExpired:
        return "Error: Python execution timed out (limit: 10s)."
    except Exception as e:
        return f"Error executing python code: {str(e)}"
    finally:
        if os.path.exists(temp_file):
            try:
                os.remove(temp_file)
            except Exception:
                pass

@mcp.tool()
def run_bash(command: str) -> str:
    """Execute a bash/shell command inside the sandbox environment. Returns stdout and stderr.
    
    Args:
        command: Bash command string to run.
    """
    try:
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=10,
            cwd=SANDBOX_DIR
        )
        output = result.stdout
        if result.stderr:
            if output:
                output += "\n"
            output += f"[stderr]\n{result.stderr}"
        return output if output else "[Execution finished with no output]"
    except subprocess.TimeoutExpired:
        return "Error: Bash execution timed out (limit: 10s)."
    except Exception as e:
        return f"Error executing bash command: {str(e)}"

@mcp.tool()
def read_file(path: str) -> str:
    """Read file content from the sandbox environment. Path is relative to sandbox root.
    
    Args:
        path: File path relative to sandbox root.
    """
    try:
        target = sanitize_path(path)
        if not os.path.exists(target):
            return f"Error: file '{path}' does not exist."
        if not os.path.isfile(target):
            return f"Error: '{path}' is not a file."
        with open(target, "r", encoding="utf-8") as f:
            return f.read()
    except Exception as e:
        return f"Error reading file: {str(e)}"

@mcp.tool()
def write_file(path: str, content: str) -> str:
    """Write content to a file in the sandbox environment. Path is relative to sandbox root.
    
    Args:
        path: File path relative to sandbox root.
        content: String content to write.
    """
    try:
        target = sanitize_path(path)
        # Create directories if needed
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            f.write(content)
        return f"Successfully wrote to file '{path}'"
    except Exception as e:
        return f"Error writing file: {str(e)}"

@mcp.tool()
def list_files(path: str = ".") -> str:
    """List files in the sandbox environment directory. Path is relative to sandbox root.
    
    Args:
        path: Folder path relative to sandbox root. Defaults to '.' (root).
    """
    try:
        target = sanitize_path(path)
        if not os.path.exists(target):
            return f"Error: path '{path}' does not exist."
        if not os.path.isdir(target):
            return f"Error: '{path}' is not a directory."
        
        items = []
        for item in os.listdir(target):
            # Skip temp script
            if item == ".temp_exec.py":
                continue
            full_item = os.path.join(target, item)
            rel_item = os.path.relpath(full_item, SANDBOX_DIR)
            item_type = "DIR" if os.path.isdir(full_item) else "FILE"
            
            if item_type == "FILE":
                size = os.path.getsize(full_item)
                items.append(f"[FILE] {rel_item} ({size} bytes)")
            else:
                items.append(f"[DIR] {rel_item}")
        
        return "\n".join(items) if items else "(empty directory)"
    except Exception as e:
        return f"Error listing files: {str(e)}"

if __name__ == "__main__":
    # FastMCP run runs via stdio by default when executed directly
    mcp.run()
