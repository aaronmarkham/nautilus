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

const usage = `nautilus-live: ask something, and watch the answer being worked out.

    nautilus-live "how do I run a Lambda function every weekday at 9am?"
    nautilus-live                    look around in what was found before, and ask more
    nautilus-live --feed facts.jsonl --rules rules.yaml     your own claims, one at a time
    nautilus-live --library          the same in a browser, with the pages it came from
    nautilus-live --demo             a story that comes with it

It searches AWS documentation, reads the pages, and keeps the facts in a Nautilus store.
The work is done by "nautilus ask", so the Python package has to be installed as well.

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
	store := flag.String("store", "", "the store's folder (default $NAUTILUS_STORE, or ~/.nautilus)")
	pages := flag.Int("pages", 6, "how many pages to read for a question")
	feed := flag.String("feed", "", "record claims from this JSONL file, one at a time, and watch")
	wait := flag.Float64("wait", .4, "with -feed, seconds between claims")
	rules := flag.String("rules", "", "with -feed, a YAML file that says how facts are judged")
	one := flag.Bool("one", false, "with -feed, take it that a key the schema doesn't mention has one right value")
	library := flag.Bool("library", false, "look around in the store in a browser: the shells, and the pages behind them")
	demo := flag.Bool("demo", false, "play the story of Everest and an S3 link")
	replay := flag.Bool("replay", false, "play the store's log from the start")
	pace := flag.Float64("pace", .3, "seconds between events when several are waiting")
	frame := flag.String("frame", "", "print one frame, such as 100x30, and stop")
	colour := flag.Int("color", -1, "24 for true colour, 8 for 256 colours, 0 for none (default: ask the terminal)")
	flag.Usage = func() { fmt.Fprint(flag.CommandLine.Output(), usage); flag.PrintDefaults() }
	flag.Parse()
	question := strings.TrimSpace(strings.Join(flag.Args(), " "))
	if st, err := os.Stat(question); question != "" && err == nil && (st.IsDir() || strings.HasSuffix(question, ".jsonl")) {
		*store, question = question, "" // it was a store
	}
	if *rules != "" && *feed == "" {
		fail(errors.New("-rules goes with -feed. For a store you have, put the file in it as nautilus.yaml"))
	}
	if *library && *feed != "" {
		fail(errors.New("-library shows what is on record. Feed the claims first, then open it with -library -store, or press b while they come in"))
	}
	if *store == "" && *feed == "" {
		*store = os.Getenv("NAUTILUS_STORE")
	}
	trial := ""
	if *store == "" && *feed != "" { // a trial starts from nothing, and stays out of your own memory
		dir, err := os.MkdirTemp("", "nautilus-")
		if err != nil {
			fail(err)
		}
		*store, trial = dir, dir
	}
	if *store == "" {
		home, _ := os.UserHomeDir()
		*store = filepath.Join(home, ".nautilus")
	}
	if *colour < 0 {
		*colour = colours()
	}
	if *pace <= 0 {
		fail(errors.New("-pace has to be more than 0"))
	}
	path := logPath(*store)
	tail := &Tail{Path: path}
	if *demo {
		tail.Told, *replay = demoLog, true
		paced := false
		flag.Visit(func(f *flag.Flag) { paced = paced || f.Name == "pace" })
		if !paced {
			*pace = 1.3 // slow enough to read
		}
	}
	if *library {
		shelves := &Library{Path: path, Told: tail.Told}
		url, err := shelves.serve()
		if err != nil {
			fail(err)
		}
		fmt.Printf("The library is open at %s\nPress Ctrl-C to close it.\n", url)
		if !browse(url) {
			fmt.Println("Open that address in a browser.")
		}
		<-interrupted()
		shelves.work.stop()
		return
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
		if len(past) > 0 && quiet(past[len(past)-1]) {
			for _, p := range v.World.Places {
				p.halted()
			}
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
	if !*demo && *feed == "" {
		signIn(os.Stdin, os.Stdout)
	}
	work := &Worker{Store: filepath.Dir(path), Pages: *pages}
	if *feed != "" {
		if err := work.feed(*feed, *rules, *wait, *one); err != nil {
			fail(err)
		}
		v.Running = true
	} else if question != "" {
		v.ask(work, question)
	} else if len(past) == 0 && !*demo {
		v.Typing = true
	}
	if err := run(v, tail, work, *colour); err != nil {
		fail(err)
	}
	if trial != "" {
		fmt.Printf("To look at this again: nautilus-live --store \"%s\"\n", filepath.ToSlash(trial))
	}
}

// quiet is whether a log has had nothing new for longer than any step of a question takes.
func quiet(last Event) bool {
	at, err := time.Parse(time.RFC3339, last.TS)
	return err != nil || time.Since(at) > 11*time.Minute
}

func fail(err error) {
	fmt.Fprintln(os.Stderr, "nautilus-live:", err)
	os.Exit(1)
}

func run(v *View, tail *Tail, work *Worker, colour int) error {
	restore, err := raw()
	if err != nil {
		return fmt.Errorf("this needs a terminal. In Git Bash's own window, put winpty in front (%w)", err)
	}
	// Its own screen, no cursor. Put back whatever happens.
	fmt.Print("\x1b[?1049h\x1b[?25l")
	defer func() {
		fmt.Print("\x1b[0m\x1b[?25h\x1b[?1049l")
		restore()
		work.stop()
		if v.shelves != nil {
			v.shelves.work.stop()
		}
	}()
	keys, stop := make(chan string, 64), interrupted()
	go func() {
		b := make([]byte, 256)
		held := []byte{}
		for {
			n, err := os.Stdin.Read(b)
			if err != nil {
				return
			}
			var out []string
			out, held = decode(append(held, b[:n]...))
			for _, k := range out {
				keys <- k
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
			if v.press(k, work, tail) {
				return nil
			}
			if k == "r" && !v.Typing {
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
					again.Library, again.shelves = v.Library, v.shelves
					again.Pace, again.Note, again.Running = v.Pace, errRewritten.Error(), v.Running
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
			if said, done := work.poll(); done {
				v.Running, v.over = false, true
				last, _, _ := tail.read() // whatever it said at the very end
				v.Queue = append(v.Queue, last...)
				if said != "" {
					v.Note = clean(said)
				}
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
