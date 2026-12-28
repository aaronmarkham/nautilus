package main

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"strings"
	"sync"
)

// Worker runs "nautilus ask". What it finds arrives through the log, like everything else.
type Worker struct {
	Store string
	Pages int

	mu   sync.Mutex
	cmd  *exec.Cmd
	done bool
	said string
}

// command finds the Python side: a command of its own, or a Python that has the package.
func command() ([]string, error) {
	if own := strings.Fields(os.Getenv("NAUTILUS_CMD")); len(own) > 0 {
		return own, nil
	}
	if p, err := exec.LookPath("nautilus"); err == nil {
		return []string{p}, nil
	}
	for _, name := range []string{"python3", "python", "py"} {
		if p, err := exec.LookPath(name); err == nil && exec.Command(p, "-c", "import nautilus_memory.ask").Run() == nil {
			return []string{p, "-m", "nautilus_memory"}, nil
		}
	}
	return nil, errors.New("can't find the nautilus command. In the nautilus folder, run: pip install -e .")
}

func (w *Worker) start(question string) error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.cmd != nil {
		return errors.New("still working on the last question")
	}
	argv, err := command()
	if err != nil {
		return err
	}
	argv = append(argv, "--store", w.Store, "ask", "--pages", fmt.Sprint(w.Pages), "--", question)
	c := exec.Command(argv[0], argv[1:]...)
	c.Env = append(os.Environ(), "PYTHONIOENCODING=utf-8", "PYTHONUTF8=1")
	var out bytes.Buffer
	c.Stderr = &out
	if err := c.Start(); err != nil {
		return err
	}
	w.cmd = c
	go func() {
		err := c.Wait()
		w.mu.Lock()
		defer w.mu.Unlock()
		w.cmd, w.done, w.said = nil, true, ""
		if err != nil {
			lines := strings.Split(strings.TrimSpace(out.String()), "\n")
			w.said = strings.TrimPrefix(strings.TrimSpace(lines[len(lines)-1]), "Error: ")
			if w.said == "" {
				w.said = err.Error()
			}
		}
	}()
	return nil
}

// poll says once that the work is over, and what went wrong if something did.
func (w *Worker) poll() (string, bool) {
	w.mu.Lock()
	defer w.mu.Unlock()
	done := w.done
	w.done = false
	return w.said, done
}

func (w *Worker) stop() {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.cmd != nil {
		w.cmd.Process.Kill()
	}
}

func (v *View) ask(work *Worker, question string) {
	if err := work.start(question); err != nil {
		v.Note = clean(err.Error())
		return
	}
	v.Running, v.Follow, v.touched, v.Paused, v.Note = true, true, false, false, ""
}
