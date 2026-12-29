//go:build windows

package main

import (
	"os"
	"os/exec"
	"os/signal"
	"strconv"
	"syscall"
	"unsafe"
)

var (
	kernel  = syscall.NewLazyDLL("kernel32.dll")
	setMode = kernel.NewProc("SetConsoleMode")
	info    = kernel.NewProc("GetConsoleScreenBufferInfo")
	setCP   = kernel.NewProc("SetConsoleOutputCP")
	getCP   = kernel.NewProc("GetConsoleOutputCP")
)

func raw() (func(), error) {
	in, out := syscall.Handle(os.Stdin.Fd()), syscall.Handle(os.Stdout.Fd())
	var inWas, outWas uint32
	if err := syscall.GetConsoleMode(in, &inWas); err != nil {
		return nil, err
	}
	if err := syscall.GetConsoleMode(out, &outWas); err != nil {
		return nil, err
	}
	cp, _, _ := getCP.Call()
	// Keys one at a time, not echoed, with arrows as escape codes. Then colour codes on the way out, and UTF-8.
	if ok, _, err := setMode.Call(uintptr(in), uintptr(inWas&^(0x2|0x4)|0x200)); ok == 0 {
		return nil, err
	}
	if ok, _, err := setMode.Call(uintptr(out), uintptr(outWas|0x1|0x4)); ok == 0 {
		setMode.Call(uintptr(in), uintptr(inWas))
		return nil, err
	}
	setCP.Call(65001)
	return func() {
		setMode.Call(uintptr(in), uintptr(inWas))
		setMode.Call(uintptr(out), uintptr(outWas))
		setCP.Call(cp)
	}, nil
}

func size() (int, int) {
	var b struct {
		w, h, x, y                       int16
		attr                             uint16
		left, top, right, bottom, mw, mh int16
	}
	if ok, _, _ := info.Call(os.Stdout.Fd(), uintptr(unsafe.Pointer(&b))); ok == 0 || b.right <= b.left {
		return 80, 24
	}
	return int(b.right-b.left) + 1, int(b.bottom-b.top) + 1
}

func interrupted() <-chan os.Signal {
	c := make(chan os.Signal, 1)
	signal.Notify(c, os.Interrupt)
	return c
}

func apart(c *exec.Cmd) {}

// There is no polite way that reaches a program without a console of its own. The app says that the
// question was stopped the next time it starts.
func interrupt(c *exec.Cmd) { end(c) }

// end stops a program and whatever it started.
func end(c *exec.Cmd) {
	if exec.Command("taskkill", "/T", "/F", "/PID", strconv.Itoa(c.Process.Pid)).Run() != nil {
		c.Process.Kill()
	}
}
