//go:build !windows

package main

import (
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"strings"
	"syscall"
)

// stty comes with every Unix, and saves a dependency.
func stty(args ...string) (string, error) {
	c := exec.Command("stty", args...)
	c.Stdin = os.Stdin
	out, err := c.Output()
	return strings.TrimSpace(string(out)), err
}

func raw() (func(), error) {
	was, err := stty("-g")
	if err != nil {
		return nil, err
	}
	if _, err := stty("-icanon", "-echo", "min", "1"); err != nil {
		return nil, err
	}
	return func() { stty(was) }, nil
}

func size() (int, int) {
	var w, h int
	out, _ := stty("size")
	if n, _ := fmt.Sscanf(out, "%d %d", &h, &w); n != 2 || w < 1 || h < 1 {
		return 80, 24
	}
	return w, h
}

func interrupted() <-chan os.Signal {
	c := make(chan os.Signal, 1)
	signal.Notify(c, os.Interrupt, syscall.SIGTERM, syscall.SIGHUP)
	return c
}

// apart puts a program in a group of its own, with whatever it starts, so that all of it can be stopped.
func apart(c *exec.Cmd) { c.SysProcAttr = &syscall.SysProcAttr{Setpgid: true} }

func interrupt(c *exec.Cmd) { syscall.Kill(-c.Process.Pid, syscall.SIGINT) }

func end(c *exec.Cmd) { syscall.Kill(-c.Process.Pid, syscall.SIGKILL) }
