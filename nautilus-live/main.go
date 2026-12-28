// nautilus-live draws a Nautilus memory in the terminal while it changes.
//
// It reads the log that every store keeps, nautilus-log.jsonl, and never writes to it. All the
// deciding was done by Nautilus: this only shows what the log says.
package main

import (
	_ "embed"
	"errors"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"
)

//go:embed demo.jsonl
var demoLog []byte // made by testdata/make.py from examples/live/play.py

const usage = `nautilus-live: watch a Nautilus memory as it changes.

    nautilus-live --demo             a story that comes with it
    nautilus-live [flags] [STORE]

STORE is the store's folder, or its nautilus-log.jsonl. Without one, it uses
$NAUTILUS_STORE, or ~/.nautilus. If there is none, it plays the demo.

`

func colours() int {
	term, ct := os.Getenv("TERM"), os.Getenv("COLORTERM")
	switch {
	case os.Getenv("NO_COLOR") != "" || term == "dumb":
		return 0
	case ct == "truecolor" || ct == "24bit" || os.Getenv("WT_SESSION") != "" || strings.Contains(term, "direct"):
		return 24
	}
	return 8
}

func main() {
	demo := flag.Bool("demo", false, "play the story of Everest and an S3 link")
	replay := flag.Bool("replay", false, "play the log from the start, instead of picking up where it is")
	pace := flag.Float64("pace", .5, "seconds between events when several are waiting")
	frame := flag.String("frame", "", "print one frame, such as 100x30, and stop")
	colour := flag.Int("color", -1, "24 for true colour, 8 for 256 colours, 0 for none (default: ask the terminal)")
	flag.Usage = func() { fmt.Fprint(flag.CommandLine.Output(), usage); flag.PrintDefaults() }
	flag.Parse()
	where := flag.Arg(0)
	if where == "" {
		where = os.Getenv("NAUTILUS_STORE")
	}
	if where == "" {
		home, _ := os.UserHomeDir()
		where = filepath.Join(home, ".nautilus")
		if _, err := os.Stat(logPath(where)); err != nil {
			*demo = true
		}
	}
	if *colour < 0 {
		*colour = colours()
	}
	if *pace <= 0 {
		fail(errors.New("-pace has to be more than 0"))
	}
	path := logPath(where)
	tail := &Tail{Path: path}
	if *demo {
		tail.Told, *replay = demoLog, true
		paced := false
		flag.Visit(func(f *flag.Flag) { paced = paced || f.Name == "pace" })
		if !paced {
			*pace = 1.3 // slow enough to read
		}
	} else if _, err := os.Stat(filepath.Dir(path)); err != nil {
		fail(err)
	}
	v := newView(path)
	v.Pace, v.Steady = *pace, *demo
	if *demo {
		v.Note = "DEMO"
	}
	past, bad, err := tail.read()
	if err != nil {
		fail(err)
	}
	if bad > 0 {
		v.Note = fmt.Sprintf("%d lines of the log couldn't be read", bad)
	}
	if *replay && *frame == "" {
		v.Queue = past
	} else {
		for _, e := range past {
			v.take(e, 0, false)
		}
	}
	if *frame != "" {
		var w, h int
		if n, _ := fmt.Sscanf(*frame, "%dx%d", &w, &h); n != 2 || w < 1 || h < 1 || w > 1000 || h > 1000 {
			fail(errors.New("-frame wants a size, such as 100x30"))
		}
		c := newCanvas(w, h, *colour)
		v.draw(c, 100)
		fmt.Println(c.render("\n"))
		return
	}
	if err := run(v, tail, *colour); err != nil {
		fail(err)
	}
}

func fail(err error) {
	fmt.Fprintln(os.Stderr, "nautilus-live:", err)
	os.Exit(1)
}

func run(v *View, tail *Tail, colour int) error {
	restore, err := raw()
	if err != nil {
		return fmt.Errorf("this needs a terminal. In Git Bash's own window, put winpty in front (%w)", err)
	}
	// Its own screen, no cursor. Put back whatever happens.
	fmt.Print("\x1b[?1049h\x1b[?25l")
	defer func() {
		fmt.Print("\x1b[0m\x1b[?25h\x1b[?1049l")
		restore()
	}()
	keys, stop := make(chan byte, 32), interrupted()
	go func() {
		b := make([]byte, 32)
		for {
			n, err := os.Stdin.Read(b)
			if err != nil {
				return
			}
			for i := 0; i < n; i++ {
				if b[i] == 0x1b && i+2 < n && b[i+1] == '[' { // an arrow key
					keys <- map[byte]byte{'C': '>', 'D': '<', 'A': '<', 'B': '>'}[b[i+2]]
					i += 2
					continue
				}
				keys <- b[i]
			}
		}
	}()
	start := time.Now()
	tick := time.NewTicker(time.Second / 20)
	defer tick.Stop()
	w, h := size()
	checked, sized := time.Now(), time.Now()
	last := ""
	for {
		select {
		case <-stop:
			return nil
		case k := <-keys:
			switch k {
			case 'q', 3, 4:
				return nil
			case ' ':
				v.Paused = !v.Paused
			case '>', '\t', 'l':
				v.turn(1)
			case '<', 'h':
				v.turn(-1)
			case 'f':
				v.Follow = true
			case '+', '=':
				v.Pace = max(.05, v.Pace/1.5)
			case '-':
				v.Pace = min(5, v.Pace*1.5)
			case 'r':
				tail.off, tail.rest = 0, nil
				again := newView(v.Path)
				again.Pace, again.Steady = v.Pace, v.Steady
				if v.Steady {
					again.Note = v.Note
				}
				*v = *again
				checked = time.Time{}
			}
		case <-tick.C:
			now := time.Since(start).Seconds()
			if time.Since(sized) > time.Second/2 {
				if nw, nh := size(); nw != w || nh != h {
					w, h, last = nw, nh, ""
					fmt.Print("\x1b[2J")
				}
				sized = time.Now()
			}
			if time.Since(checked) > 120*time.Millisecond {
				news, bad, err := tail.read()
				if errors.Is(err, errRewritten) {
					again := newView(v.Path)
					again.Pace, again.Note = v.Pace, errRewritten.Error()
					*v = *again
				} else if err != nil {
					v.Note = clean(err.Error())
				}
				if bad > 0 {
					v.Note = fmt.Sprintf("%d lines of the log couldn't be read", bad)
				}
				v.Queue = append(v.Queue, news...)
				checked = time.Now()
			}
			v.step(now)
			c := newCanvas(w, h, colour)
			v.draw(c, now)
			if s := c.render("\r\n"); s != last {
				// Both ends of the frame are marked, so terminals that can will show it all at once.
				fmt.Print("\x1b[?2026h\x1b[H" + s + "\x1b[?2026l")
				last = s
			}
		}
	}
}
