"""Chạy lệnh ngoài có giới hạn thời gian, hết giờ thì dừng CẢ cây tiến trình (claude.cmd -> node...)."""
import os
import signal
import subprocess


def _kill_tree(p):
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, timeout=20)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        p.kill()
    except OSError:
        pass


def run(cmd, input_text="", timeout=300, env=None, cwd=None):
    """Như subprocess.run(text=True) nhưng nội dung dài đi qua stdin (dòng lệnh Windows chỉ dài tối đa ~32.000 ký tự,
    và claude.cmd chỉ nhận dòng đầu của tham số). Hết giờ: raise subprocess.TimeoutExpired sau khi đã dừng hết."""
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         encoding="utf-8", errors="replace", env=env, cwd=cwd, start_new_session=os.name != "nt")
    try:
        out, err = p.communicate(input_text or "", timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        try:
            p.communicate(timeout=10)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        raise
    except BaseException:
        _kill_tree(p)
        raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)
