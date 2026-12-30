package main

import (
	"os/exec"
	"runtime"
	"strings"
	"unicode"
	"unicode/utf8"
)

// decode turns what the terminal sends into keys, and hands back what isn't complete yet.
func decode(b []byte) (out []string, held []byte) {
	for len(b) > 0 {
		if b[0] == 0x1b && len(b) >= 3 && (b[1] == '[' || b[1] == 'O') {
			i := 2
			for i < len(b)-1 && (b[i] < 0x40 || b[i] > 0x7e) {
				i++
			}
			if k := map[byte]string{'A': "up", 'B': "down", 'C': "right", 'D': "left", 'Z': "backtab"}[b[i]]; k != "" {
				out = append(out, k)
			}
			b = b[i+1:]
			continue
		}
		switch b[0] {
		case 0x1b:
			out, b = append(out, "esc"), b[1:]
			continue
		case '\r', '\n':
			out, b = append(out, "enter"), b[1:]
			continue
		case '\t':
			out, b = append(out, "tab"), b[1:]
			continue
		case 0x7f, 0x08:
			out, b = append(out, "back"), b[1:]
			continue
		case 3, 4:
			out, b = append(out, "stop"), b[1:]
			continue
		}
		if !utf8.FullRune(b) {
			return out, append([]byte(nil), b...)
		}
		r, n := utf8.DecodeRune(b)
		if unicode.IsPrint(r) && r != utf8.RuneError {
			out = append(out, string(r))
		}
		b = b[n:]
	}
	return out, nil
}

// press does what a key asks for, and says whether that was to stop.
func (v *View) press(k string, work *Worker, tail *Tail) bool {
	if k == "stop" {
		return true
	}
	if v.Typing {
		switch k {
		case "esc":
			v.Typing = false
		case "back":
			if len(v.Text) > 0 {
				v.Text = v.Text[:len(v.Text)-1]
			}
		case "enter":
			if q := strings.TrimSpace(string(v.Text)); q != "" {
				v.Typing, v.Text = false, nil
				v.ask(work, q)
			}
		default:
			if r := []rune(k); len(r) == 1 && len(v.Text) < 500 {
				v.Text = append(v.Text, r[0])
			}
		}
		return false
	}
	switch k {
	case "q":
		return true
	case "/":
		v.Typing, v.Note = true, ""
	case " ":
		v.Paused = !v.Paused
	case "up", "k":
		v.move(-1)
	case "down", "j":
		v.move(1)
	case "enter":
		v.enter()
	case "esc", "back":
		v.up()
	case "right", "l":
		v.tab(1)
	case "left", "h":
		v.tab(-1)
	case "tab":
		v.turn(1)
	case "backtab":
		v.turn(-1)
	case "f":
		v.Follow, v.touched = true, false
		v.back()
	case "o":
		url := ""
		if r := v.picked(); r != nil {
			url = r.url
			if url == "" && r.fact != nil {
				for _, h := range v.place().voices(*r.fact) {
					if url == "" {
						url = h.URL
					}
				}
			}
		}
		if url == "" && v.Page != nil {
			url = v.Page.URL
		}
		if !browse(url) {
			v.Note = "No page to open here."
		}
	case "b":
		if v.Library == "" {
			shelves := &Library{Path: v.Path, Told: tail.Told}
			url, err := shelves.serve()
			if err != nil {
				v.Note = clean(err.Error())
				return false
			}
			v.Library, v.shelves = url, shelves
		}
		v.Note = "The library is at " + v.Library
		browse(v.Library)
	case "+", "=":
		v.Pace = max(.05, v.Pace/1.5)
	case "-":
		v.Pace = min(5, v.Pace*1.5)
	case "r":
		tail.off, tail.rest = 0, nil
		again := newView(v.Path)
		again.Library, again.shelves = v.Library, v.shelves
		again.Pace, again.Steady, again.Running, again.over = v.Pace, v.Steady, v.Running, !v.Running
		if v.Steady {
			again.Note = v.Note
		}
		*v = *again
	}
	return false
}

// browse opens a page. The address came out of the log, so nothing but https gets through.
func browse(url string) bool {
	if !strings.HasPrefix(url, "https://") && !strings.HasPrefix(url, "http://127.0.0.1:") || strings.ContainsAny(url, " \"'`<>|^\\") {
		return false
	}
	var c *exec.Cmd
	switch runtime.GOOS {
	case "windows":
		c = exec.Command("rundll32", "url.dll,FileProtocolHandler", url)
	case "darwin":
		c = exec.Command("open", url)
	default:
		c = exec.Command("xdg-open", url)
	}
	if c.Start() != nil {
		return false
	}
	go c.Wait()
	return true
}
