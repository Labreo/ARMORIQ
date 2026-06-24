import subprocess
import sys
import time
import signal
import os

processes = []

def signal_handler(sig, frame):
    print("\n" + "=" * 50)
    print("Stopping all services... Please wait.")
    print("=" * 50)
    for name, proc in processes:
        print(f"Terminating {name} (PID: {proc.pid})...")
        try:
            # Terminate process group or single process depending on OS
            proc.terminate()
            # Wait for it to exit
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            print(f"Force-killing {name} (PID: {proc.pid})...")
            try:
                proc.kill()
            except Exception:
                pass
        except Exception as e:
            print(f"Error terminating {name}: {e}")
    print("All services stopped.")
    sys.exit(0)

def main():
    # Set up signal handlers for graceful exit
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # Resolve executable paths
    venv_python = "./.venv/bin/python"
    if not os.path.exists(venv_python):
        print(f"Error: Virtual environment python not found at {venv_python}.")
        print("Please run 'uv venv && uv pip install -r requirements.txt' first.")
        sys.exit(1)

    print("=" * 60)
    print("Starting Guarded Agent with MCP Support System...")
    print("=" * 60)

    # 1. Start Policy Engine (Port 8001)
    print("[1/3] Starting Policy Engine Sidecar on port 8001...")
    policy_proc = subprocess.Popen(
        [venv_python, "-m", "uvicorn", "policy_engine.main:app", "--host", "0.0.0.0", "--port", "8001"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1
    )
    processes.append(("Policy Engine", policy_proc))
    
    # Wait a moment for Policy Engine to start
    time.sleep(2)

    # 2. Start Agent Backend (Port 8000)
    print("[2/3] Starting Agent Service on port 8000...")
    agent_proc = subprocess.Popen(
        [venv_python, "-m", "uvicorn", "agent.main:app", "--host", "0.0.0.0", "--port", "8000"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1
    )
    processes.append(("Agent Service", agent_proc))

    # 3. Start Frontend Dashboard (Port 5173)
    print("[3/3] Starting React Dashboard (Vite) on port 5173...")
    frontend_proc = subprocess.Popen(
        ["npm", "run", "dev", "--prefix", "dashboard", "--", "--port", "5173", "--host"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1
    )
    processes.append(("React Dashboard", frontend_proc))

    print("\n" + "=" * 60)
    print("System is running!")
    print("- Policy Engine Admin UI: http://localhost:8001/api/rules")
    print("- Agent Service API:      http://localhost:8000/api/health")
    print("- React Dashboard App:    http://localhost:5173")
    print("Press Ctrl+C to terminate all services.")
    print("=" * 60 + "\n")

    # Helper to stream outputs asynchronously
    import threading
    
    def log_streamer(name, proc):
        for line in iter(proc.stdout.readline, ''):
            clean_line = line.strip()
            if clean_line:
                # Color code prefix for readability
                if "error" in clean_line.lower() or "fail" in clean_line.lower():
                    print(f"\033[91m[{name}]\033[0m {clean_line}")
                elif "warn" in clean_line.lower():
                    print(f"\033[93m[{name}]\033[0m {clean_line}")
                else:
                    print(f"[{name}] {clean_line}")
        proc.stdout.close()

    # Launch log streaming threads
    threads = []
    for name, proc in processes:
        t = threading.Thread(target=log_streamer, args=(name, proc), daemon=True)
        t.start()
        threads.append(t)

    # Keep orchestrator alive, monitor child processes
    while True:
        for name, proc in processes:
            poll = proc.poll()
            if poll is not None:
                print(f"\n[ALERT] {name} exited with status {poll}.")
                signal_handler(None, None)
        time.sleep(1)

if __name__ == "__main__":
    main()
