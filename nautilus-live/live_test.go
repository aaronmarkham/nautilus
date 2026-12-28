package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"testing"
	"time"
)

// The log and what it should add up to both come from the library: see testdata/make.py.
func stories(t *testing.T) (string, []Event) {
	dir := os.Getenv("NAUTILUS_TESTDATA")
	if dir == "" {
		dir = "testdata"
	}
	tail := &Tail{Path: filepath.Join(dir, "nautilus-log.jsonl")}
	events, bad, err := tail.read()
	if err != nil || bad != 0 || len(events) == 0 {
		t.Fatal(len(events), bad, err)
	}
	return dir, events
}

func TestThePictureIsWhatTheLibrarySays(t *testing.T) {
	dir, events := stories(t)
	raw, err := os.ReadFile(filepath.Join(dir, "expected.json"))
	if err != nil {
		t.Fatal(err)
	}
	want := map[string]struct {
		Facts    [][]any
		Chambers int
	}{}
	if err := json.Unmarshal(raw, &want); err != nil {
		t.Fatal(err)
	}
	w := newWorld()
	for _, e := range events {
		w.apply(e, 0)
	}
	line := func(f []any) string { b, _ := json.Marshal(f); return string(b) }
	for name, place := range want {
		p := w.Places[clean(name)]
		if p == nil {
			t.Errorf("%s is missing", name)
			continue
		}
		var got, exp []string
		for _, f := range p.Facts {
			got = append(got, line([]any{f.Key, f.Value, f.Given, f.Start, f.End, f.Disputed}))
		}
		for _, f := range place.Facts {
			f[1] = clean(f[1].(string))
			exp = append(exp, line(f))
		}
		sort.Strings(got)
		sort.Strings(exp)
		if !reflect.DeepEqual(got, exp) {
			t.Errorf("%s\n got %v\nwant %v", name, got, exp)
		}
		if n := len(p.chambers()); n != place.Chambers {
			t.Errorf("%s has %d chambers, not %d", name, n, place.Chambers)
		}
	}
}

func TestTheChainIsChecked(t *testing.T) {
	_, events := stories(t)
	check := func(events []Event) int {
		c := Chain{}
		for _, e := range events {
			c.add(e)
		}
		return c.Bad
	}
	if bad := check(events); bad != 0 {
		t.Fatal("a good log is called bad at", bad)
	}
	if bad := check(append(append([]Event{}, events[:5]...), events[6:]...)); bad != 6 {
		t.Error("a missing event wasn't noticed:", bad)
	}
	if bad := check(events[1:]); bad != 1 {
		t.Error("a missing start wasn't noticed:", bad)
	}
	was := events[3].Raw["entity"]
	events[3].Raw["entity"] = "K2"
	if bad := check(events); bad != 4 {
		t.Error("an edit wasn't noticed:", bad)
	}
	events[3].Raw["entity"] = was
}

func TestALogIsFollowedAsItGrows(t *testing.T) {
	_, events := stories(t)
	raw, _ := os.ReadFile("testdata/nautilus-log.jsonl")
	lines := bytes.SplitAfter(raw, []byte("\n"))
	path := filepath.Join(t.TempDir(), "nautilus-log.jsonl")
	tail := &Tail{Path: path}
	read := func(want int) {
		t.Helper()
		got, bad, err := tail.read()
		if err != nil || bad != 0 || len(got) != want {
			t.Fatal(len(got), bad, err, "wanted", want)
		}
	}
	write := func(b []byte) {
		f, _ := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
		defer f.Close()
		f.Write(b)
	}
	read(0) // it needn't be there yet
	write(lines[0])
	read(1)
	write(lines[1][:20]) // half a line
	read(0)
	write(lines[1][20:])
	read(1)
	if err := os.WriteFile(path, lines[0][:10], 0o600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := tail.read(); !errors.Is(err, errRewritten) {
		t.Fatal("a shorter log should be read again from the start:", err)
	}
	_ = events
}

func TestWhatAgentsWroteCannotDriveTheTerminal(t *testing.T) {
	nasty := "a\x1b[2Jb\x07\r\nc\u009b31md\u202ee"
	e := Event{Type: "shard_created", Entity: nasty, Said: []Said{{Key: nasty, Value: nasty, Who: nasty, Given: map[string]string{nasty: nasty}}},
		Changes: []Change{{What: "opened", Key: nasty, Value: nasty, At: nasty}, {What: "sealed", Key: nasty, Value: nasty, At: nasty, Why: nasty, ReplacedBy: nasty}},
		Raw:     map[string]any{}}
	v := newView("x")
	v.take(e, 1, true)
	for _, size := range [][2]int{{120, 40}, {60, 24}} {
		c := newCanvas(size[0], size[1], 0)
		v.draw(c, 1.5)
		if s := c.render("\n"); strings.ContainsAny(s, "\x1b\x07\r\u009b\u202e") || strings.Count(s, "\n") != size[1]-1 {
			t.Fatalf("%q", s)
		}
	}
	if strings.ContainsAny(v.title(), "\x1b\x07") {
		t.Fatal(v.title())
	}
}

func TestEveryFrameFillsItsWindow(t *testing.T) {
	_, events := stories(t)
	for _, size := range [][2]int{{1, 1}, {29, 9}, {30, 10}, {50, 14}, {71, 20}, {72, 20}, {100, 30}, {220, 70}} {
		v := newView("x")
		v.Queue = append([]Event{}, events...)
		for now := 0.0; now < 20; now += .7 {
			v.step(now)
			c := newCanvas(size[0], size[1], 0)
			v.draw(c, now)
			rows := strings.Split(c.render("\n"), "\n")
			if len(rows) != size[1] {
				t.Fatal(size, len(rows))
			}
			for _, r := range rows {
				if textWidth(r) != size[0] {
					t.Fatalf("%v: %d wide: %q", size, textWidth(r), r)
				}
			}
		}
	}
}

func TestAQueuePlaysInOrderAndHurriesWhenLong(t *testing.T) {
	_, events := stories(t)
	v := newView("x")
	v.Queue = append([]Event{}, events[:3]...)
	v.step(1)
	if v.Chain.N != 1 {
		t.Fatal(v.Chain.N)
	}
	v.Paused = true
	v.step(9)
	if v.Chain.N != 1 {
		t.Fatal("it went on while paused")
	}
	v.Paused = false
	v.Queue = append([]Event{}, events[1:]...)
	for now := 10.0; now < 50; now += .05 {
		v.step(now)
	}
	if v.Chain.N != len(events) || v.Chain.Bad != 0 {
		t.Fatal("still waiting after 40 seconds:", v.Chain.N, "of", len(events), v.Chain.Bad)
	}
}

func TestAFrameIsQuick(t *testing.T) {
	_, events := stories(t)
	v := newView("x")
	for _, e := range events {
		v.take(e, 0, false)
	}
	begun := time.Now()
	for i := 0; i < 10; i++ {
		c := newCanvas(200, 60, 24)
		v.draw(c, float64(i))
		c.render("\r\n")
	}
	if each := time.Since(begun) / 10; each > 300*time.Millisecond {
		t.Error("a frame takes", each)
	} else {
		t.Log("a 200x60 frame takes", each)
	}
}

func TestTheDemoPlaysAtItsOwnPaceAndAgain(t *testing.T) {
	tail := &Tail{Told: demoLog}
	for i := 0; i < 2; i++ {
		events, bad, err := tail.read()
		if len(events) < 20 || bad != 0 || err != nil {
			t.Fatal(len(events), bad, err)
		}
		if more, _, _ := tail.read(); len(more) != 0 {
			t.Fatal("it was told twice")
		}
		v := newView("")
		v.Pace, v.Steady, v.Queue = 1, true, events
		for now := 1.0; now < 10.5; now += .05 {
			v.step(now)
		}
		if v.Chain.N < 9 || v.Chain.N > 11 {
			t.Error("in ten seconds it told", v.Chain.N)
		}
		for now := 11.0; now < 60; now += .05 {
			v.step(now)
		}
		if v.Chain.N != len(events) || v.Chain.Bad != 0 {
			t.Error(v.Chain.N, v.Chain.Bad)
		}
		tail.off, tail.rest = 0, nil
	}
}
