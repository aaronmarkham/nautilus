package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"strings"
	"sync"
	"time"
)

// Worker runs "nautilus ask". What it finds arrives through the log, like everything else.
type Worker struct {
	Store string
	Pages int
	Model string // which Claude, or "" for the usual one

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

func (w *Worker) ask(question string) error {
	args := []string{"ask", "--pages", fmt.Sprint(w.Pages)}
	if w.Model != "" {
		args = append(args, "--model", w.Model)
	}
	return w.start(append(args, "--", question)...)
}

// refresh fetches the pages behind a subject again. Unless it is only a check, it reads those that changed.
func (w *Worker) refresh(name string, check bool) error {
	if check {
		return w.start("refresh", "--check", "--", name)
	}
	return w.start("refresh", "--", name)
}

// feed records claims from a file one at a time, so that they can be watched coming in.
func (w *Worker) feed(path, rules string, wait float64, one bool) error {
	args := []string{"observe", "--live", "--wait", fmt.Sprint(wait)}
	if one {
		args = append(args, "--one")
	}
	if rules != "" {
		args = append(args, "--rules", rules)
	}
	return w.start(append(args, "--", path)...)
}

func (w *Worker) start(args ...string) error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.cmd != nil {
		return errors.New("still working on the last one")
	}
	argv, err := command()
	if err != nil {
		return err
	}
	argv = append(append(argv, "--store", w.Store), args...)
	c := exec.Command(argv[0], argv[1:]...)
	c.Env = append(os.Environ(), "PYTHONIOENCODING=utf-8", "PYTHONUTF8=1")
	var out bytes.Buffer
	c.Stderr = &out
	apart(c)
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

// stop asks the work to end, so that it can say so in the log, and ends it if that takes too long.
func (w *Worker) stop() {
	w.mu.Lock()
	c := w.cmd
	w.mu.Unlock()
	if c == nil {
		return
	}
	interrupt(c)
	for i := 0; i < 40; i++ {
		time.Sleep(50 * time.Millisecond)
		w.mu.Lock()
		over := w.cmd == nil
		w.mu.Unlock()
		if over {
			return
		}
	}
	end(c)
}

func (v *View) ask(work *Worker, question string) {
	if err := work.ask(question); err != nil {
		v.Note = clean(err.Error())
		return
	}
	v.Running, v.Follow, v.touched, v.Paused, v.Note = true, true, false, false, ""
}

// signIn offers to sign in to Claude Code before the app takes over the screen, as there is no way
// to do it from inside. It stays out of the way if something else does the reading, or if Claude
// Code is too old to say whether anyone is signed in.
func signIn(in io.Reader, out io.Writer) {
	if os.Getenv("NAUTILUS_MODEL_CMD") != "" {
		return
	}
	claude, err := exec.LookPath("claude")
	if err != nil || signedIn(claude) {
		return
	}
	fmt.Fprint(out, "Claude Code does the reading, and nobody is signed in to it.\nSign in now? [Y/n] ")
	said, err := bufio.NewReader(in).ReadString('\n')
	if err != nil || strings.HasPrefix(strings.ToLower(strings.TrimSpace(said)), "n") {
		return
	}
	c := exec.Command(claude, "auth", "login")
	c.Stdin, c.Stdout, c.Stderr = in, out, os.Stderr
	if err := c.Run(); err != nil || !signedIn(claude) {
		fail(errors.New("that didn't work. Run \"claude auth login\" yourself, then start this again"))
	}
}

func signedIn(claude string) bool {
	said, _ := exec.Command(claude, "auth", "status").Output() // it fails when nobody is, and says so too
	var status struct{ LoggedIn *bool }
	return json.Unmarshal(said, &status) != nil || status.LoggedIn == nil || *status.LoggedIn
}
