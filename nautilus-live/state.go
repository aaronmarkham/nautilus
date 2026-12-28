package main

import (
	"fmt"
	"slices"
	"sort"
	"strings"
)

// Fact is one spell of something being true, as far as the log tells.
type Fact struct {
	Key, Value, Given string
	Short             string // the condition without its name, if there is just one
	Start             string
	End               string // "" while it is still open
	Disputed          bool
	Why, By           string
	Who               []string
}

func (f Fact) name() string {
	if f.Short != "" {
		return f.Value + " (" + f.Short + ")"
	}
	return f.Value
}

// Place is everything known about one entity.
type Place struct {
	Name   string
	Facts  []Fact
	Struck []Fact
	Reads  int
	Said   int
	Beat   float64 // when it last had news, for the glow on its tab
}

func (p *Place) open() []Fact {
	var out []Fact
	for _, f := range p.Facts {
		if f.End == "" {
			out = append(out, f)
		}
	}
	sort.SliceStable(out, func(i, j int) bool {
		if out[i].Key != out[j].Key {
			return out[i].Key < out[j].Key
		}
		return out[i].Start < out[j].Start
	})
	return out
}

// Chamber is what sank at one moment.
type Chamber struct {
	At    string
	Facts []Fact
}

// chambers are newest first, as the shell has them.
func (p *Place) chambers() []Chamber {
	at := map[string][]Fact{}
	for _, f := range p.Facts {
		if f.End != "" {
			at[f.End] = append(at[f.End], f)
		}
	}
	out := make([]Chamber, 0, len(at))
	for when, fs := range at {
		out = append(out, Chamber{when, fs})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].At > out[j].At })
	return out
}

type Agent struct {
	Name string
	Said int
	Beat float64
}

// World is what the log adds up to. It decides nothing: Nautilus has decided already.
type World struct {
	Places map[string]*Place
	Order  []string
	Agents map[string]*Agent
	Names  []string
	Sealed int
	Struck int
}

func newWorld() *World {
	return &World{Places: map[string]*Place{}, Agents: map[string]*Agent{}}
}

func (w *World) place(name string) *Place {
	p := w.Places[name]
	if p == nil {
		p = &Place{Name: name}
		w.Places[name] = p
		w.Order = append(w.Order, name)
	}
	return p
}

func (w *World) agent(name string) *Agent {
	a := w.Agents[name]
	if a == nil {
		a = &Agent{Name: name}
		w.Agents[name] = a
		w.Names = append(w.Names, name)
	}
	return a
}

func given(m map[string]string) string {
	parts := make([]string, 0, len(m))
	for k, v := range m {
		parts = append(parts, clean(k)+": "+clean(v))
	}
	sort.Strings(parts)
	return strings.Join(parts, ", ")
}

func (w *World) apply(e Event, now float64) {
	for _, s := range e.Said {
		a := w.agent(clean(s.Who))
		a.Said++
		a.Beat = now
	}
	if e.Entity == "" {
		return
	}
	p := w.place(clean(e.Entity))
	p.Beat = now
	p.Said += len(e.Said)
	if e.Type == "shard_resolved" {
		p.Reads++
		w.agent(clean(e.By)).Beat = now
	}
	fresh := map[int]bool{} // touched by this event, so a strike in it isn't about them
	for _, c := range e.Changes {
		w.change(p, c, fresh)
	}
}

func (w *World) change(p *Place, c Change, fresh map[int]bool) {
	f := Fact{Key: clean(c.Key), Value: clean(c.Value), Given: given(c.Given), Short: givenShort(c.Given)}
	same := func(x Fact) bool { return x.Key == f.Key && x.Value == f.Value && x.Given == f.Given }
	// Which spell of the fact this is about. Logs from before "since" was added don't say, so take the latest.
	find := func(start *string, wantOpen bool) int {
		best := -1
		for i, x := range p.Facts {
			if !same(x) || start != nil && x.Start != *start {
				continue
			}
			if best < 0 || start == nil && (x.End == "") == wantOpen {
				best = i
			}
		}
		return best
	}
	switch c.What {
	case "opened":
		f.Start = c.At
		p.Facts = append(p.Facts, f)
		fresh[len(p.Facts)-1] = true
	case "reopened":
		if i := find(c.Since, false); i >= 0 {
			p.Facts[i].End, p.Facts[i].Why, p.Facts[i].By = "", "", ""
			fresh[i] = true
		}
	case "disputed", "settled":
		if i := find(c.Since, true); i >= 0 {
			p.Facts[i].Disputed = c.What == "disputed"
		}
	case "sealed":
		if i := find(c.Since, true); i >= 0 {
			x := &p.Facts[i]
			if x.End == "" {
				w.Sealed++
			}
			x.End, x.Why, x.By, x.Who, x.Disputed = c.At, clean(c.Why), clean(c.ReplacedBy), c.Who, false
		}
	case "struck", "redrawn":
		went := func(i int, x Fact) bool {
			switch {
			case c.What == "redrawn":
				return x.Start == c.At
			case c.Took != nil:
				return slices.Contains(*c.Took, x.Start)
			}
			return !fresh[i] // a log from before "took" was added
		}
		var keep []Fact
		for i, x := range p.Facts {
			if !same(x) || !went(i, x) {
				keep = append(keep, x)
			}
		}
		p.Facts = keep
		if c.What == "struck" {
			f.Who = c.Who
			p.Struck = append(p.Struck, f)
			w.Struck++
		}
	}
}

// Line is one line of the feed.
type Line struct {
	Who, Text, Kind string
}

func about(key, value string, given map[string]string) string {
	return clean(key) + " " + clean(value) + parens(given)
}

func parens(m map[string]string) string {
	if g := givenShort(m); g != "" {
		return " (" + g + ")"
	}
	return ""
}

func givenShort(m map[string]string) string {
	if len(m) == 1 {
		for _, v := range m {
			return clean(v)
		}
	}
	return given(m)
}

func and(names []string) string {
	c := make([]string, len(names))
	for i, n := range names {
		c[i] = clean(n)
	}
	if len(c) < 2 {
		return strings.Join(c, "")
	}
	return strings.Join(c[:len(c)-1], ", ") + " and " + c[len(c)-1]
}

// tell puts an event into words, one line for each thing that happened.
func tell(e Event) []Line {
	var out []Line
	for _, s := range e.Said {
		verb := ": "
		if s.Never {
			verb = ": never "
		} else if s.Ended {
			verb = ": no longer "
		}
		out = append(out, Line{clean(s.Who), "says " + clean(s.Key) + verb + clean(s.Value) + parens(s.Given), "said"})
	}
	disputed := map[string]bool{}
	for _, c := range e.Changes {
		if c.What == "disputed" {
			disputed[about(c.Key, c.Value, c.Given)] = true
		}
	}
	for _, c := range e.Changes {
		it := about(c.Key, c.Value, c.Given)
		switch c.What {
		case "opened":
			if disputed[it] {
				continue // the next line says more
			}
			out = append(out, Line{"", "on record: " + it, "opened"})
		case "disputed":
			out = append(out, Line{"", "disputed: " + it, "disputed"})
		case "settled":
			out = append(out, Line{"", "settled: " + it, "settled"})
		case "sealed":
			why := ""
			if c.ReplacedBy != "" {
				why = ", replaced by " + clean(c.ReplacedBy)
			} else if c.Why != "" {
				why = ", " + clean(c.Why)
			}
			out = append(out, Line{"", "sealed: " + it + why, "sealed"})
		case "struck":
			out = append(out, Line{"", "struck out, never true: " + it, "struck"})
		case "reopened":
			out = append(out, Line{"", "open again: " + it, "opened"})
		case "redrawn":
			out = append(out, Line{"", "redrawn: " + it, "note"})
		}
	}
	switch e.Type {
	case "shard_resolved":
		out = append(out, Line{clean(e.By), "looked at " + clean(e.Entity), "read"})
	case "memory_outcome":
		if e.Helped != nil && *e.Helped {
			out = append(out, Line{clean(e.Agent), "says it helped", "settled"})
		} else {
			out = append(out, Line{clean(e.Agent), "says it didn't help", "disputed"})
		}
	case "claims_fetched":
		out = append(out, Line{"", fmt.Sprintf("%d claims came in from another store", e.New), "note"})
	case "rules_changed":
		out = append(out, Line{"", "the rules changed, so every layer was rebuilt", "note"})
	case "log_mended":
		out = append(out, Line{"", "the log was cut short here, and mended", "note"})
	}
	return out
}
