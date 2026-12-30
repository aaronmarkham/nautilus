package main

import (
	"fmt"
	"slices"
	"sort"
	"strings"
)

// Fact is one spell of something being true, as far as the log tells.
type Fact struct {
	Canonical         string
	Key, Value, Given string
	Short             string // the condition without its name, if there is just one
	Start             string
	End               string // "" while it is still open
	Disputed          bool
	Why, By           string
	Who               []string
	fresh             bool // the event at hand has just put it there
	id                int  // the same for as long as it is on record, whatever it is called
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
	Keys   []string
	last   string // the question before this one
	Claims []Heard
	Steps  []Step
	ids    int
	was    map[int]Fact // how it stood after the last step
	before *Place       // the answer from before, until there is a new one

	// From nautilus ask.
	Question string
	Stage    string // what is being done, or ""
	Failed   string
	Pages    []*Page
	Answer   []AnswerRow
	Rests    []Said // the facts the answer cites, from 1
	Missing  []string
	Answered string // the question that Answer is to
}

// Step is one event in the life of a shell: who said what, and what that did to it.
type Step struct {
	TS, Why                         string
	Said                            []Said
	Open, Shut, Gone, Fight, Settle []int  // facts, by number. Shut is sealed, and Gone was struck out or redrawn
	Facts                           []Fact // those that are new here, or were closed or reworded
}

// Heard is one claim, and the passage it was taken from if there is one.
type Heard struct {
	Said
	Title, URL, Quote, Because string
	Note                       string // what whoever quoted it had to add
	SHA                        string // which edition of the page
}

// Sighting is an address and what was there one day. A page can go back to what it was before.
type Sighting struct{ SHA, Read string }

// Edition is a page as it was when it was read. A page that has changed since is another edition.
type Edition struct {
	SHA, Read string
	Chars     int
}

// Page is something that was read.
type Page struct {
	Title, URL string
	Chars      int
	State      string // waiting, reading, read or failed
	Now        bool   // chosen for the question being asked now
	Why        string
	Facts      int
	Refused    []Quote
	Beat       float64
}

func (p *Place) page(url, title string) *Page {
	for _, x := range p.Pages {
		if x.URL == url && (url != "" || x.Title == title) {
			return x
		}
	}
	x := &Page{Title: title, URL: url, State: "waiting"}
	p.Pages = append(p.Pages, x)
	return x
}

func (p *Place) key(k string) int {
	for i, x := range p.Keys {
		if fold(x) == fold(k) {
			return i
		}
	}
	p.Keys = append(p.Keys, k)
	return len(p.Keys) - 1
}

func fold(s string) string {
	return strings.TrimRight(strings.ToLower(strings.Join(strings.Fields(s), " ")), ". ")
}

// struckOut is what was said about a key and taken back, unless it turned out true after all.
func (p *Place) struckOut(key string) (out []Fact) {
	seen := map[string]bool{}
	for _, f := range p.Struck {
		again := fold(f.Key) != fold(key) || seen[f.name()]
		for _, o := range p.Facts {
			again = again || fold(o.Key) == fold(f.Key) && fold(o.Value) == fold(f.Value) && o.Given == f.Given
		}
		if !again {
			seen[f.name()] = true
			out = append(out, f)
		}
	}
	return
}

// halted is for when nobody is working on a question any more, though the log never says that it ended.
func (p *Place) halted() {
	if p.Stage != "" {
		p.Stage = ""
		if len(p.Answer) == 0 {
			p.Failed = "It was stopped before there was an answer. Ask again to go on."
		}
	}
}

// voices are the claims behind a fact, with those made in other words, and the ones that took it back.
func (p *Place) voices(f Fact) (out []Heard) {
	also := map[string]bool{fold(f.Value): true}
	if f.Canonical != "" {
		also[fold(f.Canonical)] = true
	}
	apart := map[string]bool{} // what other facts go by
	for _, o := range p.Facts {
		if fold(o.Key) == fold(f.Key) && o.Given == f.Given && fold(o.Value) != fold(f.Value) {
			apart[fold(o.Value)] = true
			if o.Canonical != "" {
				apart[fold(o.Canonical)] = true
			}
		}
	}
	means := func(h Heard) bool { return also[fold(h.Value)] || h.Canonical != "" && also[fold(h.Canonical)] }
	for range 3 {
		for _, h := range p.Claims {
			if h.SameAs == "" || h.Never || h.Ended || fold(h.Key) != fold(f.Key) {
				continue
			}
			// Either can be the one it goes by. If both are on record, they were never joined.
			if other := clean(h.SameAs); means(h) && !apart[fold(other)] {
				also[fold(other)] = true
			} else if also[fold(other)] && !apart[fold(h.Value)] {
				also[fold(h.Value)] = true
			}
		}
	}
	for _, h := range p.Claims {
		if h.SameAs == "" && fold(h.Key) == fold(f.Key) && means(h) && fold(given(h.Given)) == fold(f.Given) {
			out = append(out, h)
		}
	}
	return
}

// history is what became of one key, newest first.
func (p *Place) sealed(key string) (out []Fact) {
	for _, f := range p.Facts {
		if f.End != "" && fold(f.Key) == fold(key) {
			out = append(out, f)
		}
	}
	sort.SliceStable(out, func(i, j int) bool { return out[i].End > out[j].End })
	return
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
	Places    map[string]*Place
	Order     []string
	Agents    map[string]*Agent
	Names     []string
	Sealed    int
	Struck    int
	quotes    map[string]Heard
	Editions  map[string][]Edition  // of each address, oldest first
	Seen      map[string][]Sighting // what was at each address, whenever that was something else than before
	Gone      map[string]string     // why an address couldn't be fetched the last time
	again     map[string][]Heard    // claims found on a later edition too
	current   map[string]string     // what was read last
	questions map[string]*Place     // what each question is about
}

func newWorld() *World {
	return &World{Places: map[string]*Place{}, Agents: map[string]*Agent{}, quotes: map[string]Heard{}, Editions: map[string][]Edition{},
		Seen: map[string][]Sighting{}, Gone: map[string]string{}, questions: map[string]*Place{}, again: map[string][]Heard{}, current: map[string]string{}}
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

// named is the name a place already goes by. The library doesn't mind how a name is spaced or cased.
func (w *World) named(name string) string {
	name = clean(name)
	if _, ok := w.Places[name]; ok {
		return name
	}
	for n := range w.Places {
		if strings.EqualFold(strings.Join(strings.Fields(n), " "), strings.Join(strings.Fields(name), " ")) {
			return n
		}
	}
	return name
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
	p := w.place(w.named(e.Entity))
	p.Beat = now
	p.Said += len(e.Said)
	if e.Type == "shard_resolved" {
		p.Reads++
		w.agent(clean(e.By)).Beat = now
	}
	w.asked(p, e, now)
	for _, s := range e.Said {
		h := Heard{Said: s}
		h.Key, h.Value, h.Who, h.Canonical = clean(s.Key), clean(s.Value), clean(s.Who), clean(s.Canonical)
		if q, ok := w.quotes[s.Claim]; ok {
			h.Title, h.URL, h.Quote, h.Because, h.Note, h.SHA = q.Title, q.URL, q.Quote, q.Because, q.Note, q.SHA
		} else if s.Source != "" { // it says where, though not which line
			h.URL, h.Title = clean(s.Source), h.Who
			for _, x := range p.Pages {
				if x.URL == h.URL {
					h.Title, h.SHA = x.Title, w.current[x.URL]
				}
			}
		} else if s.Never || s.Ended || s.SameAs != "" { // from a page, in a log from before that was written down
			for _, x := range p.Pages {
				if x.Title == h.Who && x.URL != "" {
					h.Title, h.URL, h.SHA = x.Title, x.URL, w.current[x.URL]
				}
			}
		}
		p.Claims = append(p.Claims, h)
		p.key(h.Key)
	}
	for _, m := range e.Means {
		for i := range p.Claims {
			if h := &p.Claims[i]; h.Key == clean(m.Key) && h.Value == clean(m.Value) {
				h.Canonical = clean(m.Canonical)
			}
		}
	}
	for _, c := range e.Changes {
		p.key(clean(c.Key))
	}
	for i := range p.Facts {
		p.Facts[i].fresh = false
	}
	for _, c := range e.Changes {
		w.change(p, c)
	}
	if len(e.Said)+len(e.Changes) > 0 {
		p.step(e)
	}
}

// keepAnswer puts the answer there is aside, for if the next question fails.
func (p *Place) keepAnswer() {
	if len(p.Answer) > 0 {
		p.before = &Place{Answer: p.Answer, Rests: p.Rests, Missing: p.Missing, Answered: p.Answered}
	}
}

// step notes what an event did, so that the page can play it back without working any of it out.
func (p *Place) step(e Event) {
	s := Step{TS: e.TS, Why: clean(e.Because)}
	for _, x := range e.Said {
		x.Key, x.Value, x.Who, x.SameAs = clean(x.Key), clean(x.Value), clean(x.Who), clean(x.SameAs)
		s.Said = append(s.Said, x)
	}
	now := make(map[int]Fact, len(p.Facts))
	for i := range p.Facts {
		if p.Facts[i].id == 0 {
			p.ids++
			p.Facts[i].id = p.ids
		}
		f := p.Facts[i]
		now[f.id] = f
		old, had := p.was[f.id]
		if !had || old.End != "" && f.End == "" {
			s.Open = append(s.Open, f.id)
		}
		if f.End != "" && (!had || old.End == "") {
			s.Shut = append(s.Shut, f.id)
		}
		if f.Disputed && !(had && old.Disputed) {
			s.Fight = append(s.Fight, f.id)
		} else if had && old.Disputed && !f.Disputed && f.End == "" {
			s.Settle = append(s.Settle, f.id)
		}
		if !had || old.End != f.End || old.Value != f.Value {
			s.Facts = append(s.Facts, f)
		}
	}
	for id := range p.was {
		if _, still := now[id]; !still {
			s.Gone = append(s.Gone, id)
		}
	}
	sort.Ints(s.Gone)
	p.was = now
	p.Steps = append(p.Steps, s)
}

// asked follows a question being worked on.
func (w *World) asked(p *Place, e Event, now float64) {
	at := func() *Page {
		x := p.page(clean(e.URL), clean(e.Title))
		x.Beat = now
		return x
	}
	switch e.Type {
	case "ask_started":
		p.keepAnswer()
		p.last, p.Question, p.Stage, p.Failed = p.Question, clean(e.Question), "planning", ""
		w.questions[p.Question] = p
	case "ask_named": // it was filed under the question until there was a better name
		name := w.named(e.Name)
		to := w.Places[name]
		if to != p && len(p.Claims) > 0 { // the question is also what something on record is called, so leave that as it was
			question, stage := p.Question, p.Stage
			p.Question, p.Stage = p.last, ""
			if p.before != nil {
				p.Answer, p.Rests, p.Missing, p.Answered = p.before.Answer, p.before.Rests, p.before.Missing, p.before.Answered
			}
			to = w.place(name)
			to.keepAnswer()
			to.Question, to.Stage, to.Failed = question, stage, ""
			w.questions[question] = to
		} else if to == nil {
			to = p
			delete(w.Places, p.Name)
			w.Places[name] = to
			for i, n := range w.Order {
				if n == p.Name {
					w.Order[i] = name
				}
			}
			to.Name = name
		} else if to != p {
			to.keepAnswer()
			to.Question, to.Stage, to.Failed = p.Question, p.Stage, ""
			w.questions[p.Question] = to
			w.forget(p)
		}
	case "ask_planned":
		p.Question, p.Stage = clean(e.Question), "searching"
		p.Answer, p.Rests, p.Missing = nil, nil, nil
		for _, x := range p.Pages {
			x.Now = false
		}
		for _, k := range e.Keys {
			p.key(clean(k))
		}
	case "ask_chose":
		p.Stage = "reading"
		for _, l := range e.Pages {
			x := p.page(clean(l.URL), clean(l.Title))
			x.State, x.Facts, x.Refused, x.Now = "waiting", 0, nil, true
		}
	case "page_read":
		x := at()
		x.State, x.Chars, p.Stage, p.Failed = "reading", e.Chars, "reading", ""
		w.current[x.URL] = e.SHA
		w.edition(x.URL, e)
	case "page_checked": // fetched again to see whether it has changed, and not read yet
		if url := clean(e.URL); e.SHA != "" {
			w.edition(url, e)
		} else {
			w.Gone[url] = clean(e.Why)
		}
	case "facts_found": // on the page as it is now, so it isn't only from the old one
		for _, q := range e.Quotes {
			h := Heard{Quote: clean(q.Quote), SHA: e.SHA}
			h.At = e.At
			w.again[q.Claim] = append(w.again[q.Claim], h)
		}
	case "page_failed":
		x := at()
		x.State, x.Why = "failed", clean(e.Why)
	case "facts_quoted":
		x := at()
		x.State = "read"
		x.Refused = append(x.Refused, e.Refused...)
		for _, q := range e.Quotes {
			if q.Because == "" && !e.Again { // or else it is the same one, read again
				x.Facts++
			}
			sha := e.SHA
			if sha == "" { // a log from before that was written down
				sha = w.current[x.URL]
			}
			w.quotes[q.Claim] = Heard{Title: x.Title, URL: x.URL, Quote: clean(q.Quote), Because: clean(q.Because), Note: clean(q.Note), SHA: sha}
		}
	case "ask_settling":
		p.Stage = "settling disagreements"
	case "ask_answered":
		p.Failed, p.Answered = "", p.Question
		p.Answer, p.Rests, p.Missing = nil, nil, nil
		for _, l := range e.Lines {
			l.Text = clean(l.Text)
			p.Answer = append(p.Answer, l)
		}
		for _, f := range e.Facts {
			f.Key, f.Value = clean(f.Key), clean(f.Value)
			p.Rests = append(p.Rests, f)
		}
		for _, m := range e.Missing {
			p.Missing = append(p.Missing, clean(m))
		}
		p.Stage = ""
	case "ask_finished":
		p.Stage = ""
	case "ask_failed":
		p.Stage, p.Failed = "", clean(e.Why)
		if p.Failed == "KeyboardInterrupt" {
			p.Failed = "it was stopped"
		}
	}
}

func (w *World) edition(url string, e Event) {
	delete(w.Gone, url)
	if s := w.Seen[url]; len(s) == 0 || s[len(s)-1].SHA != e.SHA {
		w.Seen[url] = append(s, Sighting{e.SHA, e.TS})
	}
	for _, ed := range w.Editions[url] {
		if ed.SHA == e.SHA {
			return
		}
	}
	w.Editions[url] = append(w.Editions[url], Edition{e.SHA, e.TS, e.Chars})
}

func (w *World) forget(p *Place) {
	delete(w.Places, p.Name)
	for i, n := range w.Order {
		if n == p.Name {
			w.Order = append(w.Order[:i:i], w.Order[i+1:]...)
			return
		}
	}
}

func (w *World) change(p *Place, c Change) {
	f := Fact{Key: clean(c.Key), Value: clean(c.Value), Canonical: clean(c.Canonical), Given: given(c.Given), Short: givenShort(c.Given)}
	same := func(x Fact) bool { return x.Key == f.Key && x.Value == f.Value && x.Given == f.Given }
	// Which spell of the fact this is about. Logs from before "since" was added don't say, so take the latest.
	find := func(start *string, wantOpen bool) int {
		best := -1
		for i, x := range p.Facts {
			if !same(x) || start != nil && x.Start != *start {
				continue
			}
			// With a start there can still be two for a moment: as it was, and drawn again. This is about the new one.
			if best < 0 || start != nil && (x.fresh || !p.Facts[best].fresh) || start == nil && (x.End == "") == wantOpen {
				best = i
			}
		}
		return best
	}
	switch c.What {
	case "respelled":
		now := f
		f.Value = clean(c.Was)
		for i := range p.Facts {
			if x := &p.Facts[i]; same(*x) && !x.fresh && c.Since != nil && x.Start == *c.Since {
				x.Value, x.Canonical, x.fresh = now.Value, now.Canonical, true
				break
			}
		}
	case "opened":
		f.Start = c.At
		f.fresh = true
		p.Facts = append(p.Facts, f)
	case "reopened":
		if i := find(c.Since, false); i >= 0 {
			p.Facts[i].End, p.Facts[i].Why, p.Facts[i].By = "", "", ""
			p.Facts[i].fresh = true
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
		went := func(x Fact) bool {
			switch {
			case x.fresh: // this same event has put it there
				return false
			case c.What == "redrawn":
				return x.Start == c.At
			case c.Took != nil:
				return slices.Contains(*c.Took, x.Start)
			}
			return true // a log from before "took" was added
		}
		var keep []Fact
		for _, x := range p.Facts {
			if !same(x) || !went(x) {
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
	case "rules_changed":
		if e.File != "" { // otherwise it is only a new key being declared
			out = append(out, Line{"", "the rules in " + clean(e.File) + " changed, and every fact was judged again", "note"})
		}
	case "claims_fetched":
		out = append(out, Line{"", fmt.Sprintf("%d claims came in from another store", e.New), "note"})
	case "ask_started":
		out = append(out, Line{"", "asked: " + clean(e.Question), "ask"})
	case "ask_searched":
		out = append(out, Line{"", fmt.Sprintf("searched \"%s\": %d pages", clean(e.Phrase), len(e.Found)), "ask"})
	case "ask_chose":
		out = append(out, Line{"", fmt.Sprintf("chose %d pages to read", len(e.Pages)), "ask"})
	case "page_read":
		out = append(out, Line{clean(e.Title), "opened, reading", "page"})
	case "page_checked":
		said := "the same as before"
		if e.Why != "" {
			said = "couldn't be fetched: " + clean(e.Why)
		} else if e.Changed {
			said = "there is a newer edition"
		}
		out = append(out, Line{clean(e.Title), said, "page"})
	case "page_failed":
		out = append(out, Line{clean(e.Title), "couldn't be used: " + clean(e.Why), "struck"})
	case "facts_quoted":
		for _, q := range e.Refused {
			out = append(out, Line{clean(e.Title), "refused, the quote isn't on the page: " + clean(q.Key) + " " + clean(q.Value), "struck"})
		}
	case "ask_settling":
		out = append(out, Line{"", "pages disagree about " + and(e.Keys) + ", so those passages are read again", "disputed"})
	case "ask_answered":
		out = append(out, Line{"", "answered", "settled"})
	case "ask_finished":
		out = append(out, Line{"", fmt.Sprintf("done in %d seconds", e.Seconds), "ask"})
	case "ask_failed":
		out = append(out, Line{"", "stopped: " + clean(e.Why), "struck"})
	case "log_mended":
		out = append(out, Line{"", "the log was cut short here, and mended", "note"})
	}
	return out
}
