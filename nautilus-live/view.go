package main

import (
	"fmt"
	"math"
	"sort"
	"strconv"
	"strings"
)

var num = strconv.Itoa

// View puts the world on the screen.
type View struct {
	World  *World
	Chain  Chain
	Scenes map[string]*Scene
	Feed   []Line
	Focus  string // the place on show
	Follow bool   // move to wherever something happens
	Paused bool
	Path   string
	Queue  []Event
	Note   string
	next   float64
	Pace   float64 // seconds between events
	Steady bool    // keep to the pace however many are waiting

	// Looking around.
	Tab     int    // of tabs
	Sel     int    // the row picked
	Detail  *Fact  // open in full
	Page    *Page  // or this
	top     int    // first line shown
	from    []int  // the rows that led here
	touched bool   // someone is looking around, so don't change what they look at
	Typing  bool   // a question
	Text    []rune // so far
	Running bool   // a question is being worked on by us
	over    bool   // it has ended, and what it logged is still coming in
}

var tabs = []string{"Answer", "Facts", "Pages"}

func newView(path string) *View {
	return &View{World: newWorld(), Scenes: map[string]*Scene{}, Follow: true, Path: path, Pace: .3, Tab: 1}
}

func (v *View) scene(name string) *Scene {
	s := v.Scenes[name]
	if s == nil {
		s = newScene()
		v.Scenes[name] = s
	}
	return s
}

func (v *View) place() *Place { return v.World.Places[v.Focus] }

func (v *View) colour(agent string) RGB {
	for i, n := range v.World.Names {
		if n == agent {
			return agentColours[i%len(agentColours)]
		}
	}
	return dim
}

// take applies one event. Shown is false for history that was there before we looked.
func (v *View) take(e Event, now float64, shown bool) {
	v.Chain.add(e)
	was := now
	if !shown {
		was = -99
	}
	name := v.World.named(e.Entity)
	v.World.apply(e, was)
	if e.Type == "page_read" {
		v.World.agent(clean(e.Title)) // so that it has its colour before it says anything
	}
	lines := tell(e)
	v.Feed = append(v.Feed, lines...)
	if len(v.Feed) > 500 {
		v.Feed = append([]Line(nil), v.Feed[len(v.Feed)-500:]...)
	}
	if name == "" {
		return
	}
	if e.Type == "ask_named" {
		if v.Focus == name {
			v.Focus = v.World.named(e.Name)
		}
		name = v.World.named(e.Name)
	}
	if e.Type == "ask_started" && shown {
		v.back()
		v.Follow, v.touched, v.Tab, v.Focus = true, false, 1, name
	}
	if v.Follow || v.Focus == "" {
		if v.Focus != name {
			v.Focus = name
			v.back()
			v.Sel = 0
		}
	}
	p := v.World.Places[name]
	if e.Type == "ask_failed" && v.Focus == name {
		v.back()
		v.Tab, v.Sel = 0, 0
	} else if e.Type == "ask_answered" && !v.touched && v.Focus == name {
		v.Tab, v.Sel, v.top = 0, 0, 0
	} else if !v.touched && v.Focus == name && len(p.Answer) == 0 && p.Failed == "" {
		v.Tab = 1
	}
	if !shown {
		if v.Focus == name && len(p.Answer) > 0 && !v.touched {
			v.Tab = 0
		}
		return
	}
	s := v.scene(name)
	for _, said := range e.Said {
		s.shoot(clean(said.Who), p.key(clean(said.Key)), v.colour(clean(said.Who)), now)
	}
	land := now
	if len(e.Said) > 0 {
		land += .6
	}
	for _, c := range e.Changes {
		l := p.key(clean(c.Key))
		switch c.What {
		case "sealed":
			s.sink[l] = land
		case "struck":
			s.burst(l, land)
		case "disputed":
			s.light(l, amber, land)
		case "settled":
			s.light(l, green, land)
		case "opened", "reopened":
			s.light(l, blue, land)
		}
	}
	if e.Type == "shard_resolved" || e.Type == "ask_answered" {
		s.dig = now
	}
}

var kindColour = map[string]RGB{"said": ink, "opened": live, "disputed": amber, "settled": green, "sealed": old[0],
	"struck": red, "read": {255, 240, 190}, "note": dim, "ask": {200, 210, 235}, "page": dim}
var kindMark = map[string]string{"said": "●", "opened": "+", "disputed": "≠", "settled": "=", "sealed": "▼", "struck": "×", "read": "◌", "note": "·", "ask": "?", "page": "□"}

// step lets the next event in, when its turn comes. A long queue is hurried through.
func (v *View) step(now float64) {
	for len(v.Queue) > 0 && !v.Paused && now >= v.next {
		e := v.Queue[0]
		v.Queue = v.Queue[1:]
		v.take(e, now, true)
		pace := v.Pace
		if len(v.Queue) > 12 && !v.Steady {
			pace *= 12 / float64(len(v.Queue))
		}
		if len(e.Said)+len(e.Changes) == 0 {
			pace *= .5
		}
		v.next = math.Max(v.next, now-.25) + pace
	}
	if v.over && len(v.Queue) == 0 {
		v.over = false
		if p := v.place(); p != nil {
			p.halted() // if it was cut off
		}
	}
}

// subjects are the places worth going to. A question that failed before anything was learnt isn't,
// once you have moved on from it.
func (v *View) subjects() (out []string) {
	for _, n := range v.World.Order {
		if p := v.World.Places[n]; n == v.Focus || p.Failed == "" || len(p.Claims) > 0 {
			out = append(out, n)
		}
	}
	return
}

func (v *View) turn(by int) {
	names := v.subjects()
	if len(names) == 0 {
		return
	}
	at := 0
	for i, n := range names {
		if n == v.Focus {
			at = i
		}
	}
	v.back()
	v.Focus, v.Follow, v.Sel, v.top = names[(at+by+len(names))%len(names)], false, 0, 0
	v.Tab = 1
	if p := v.place(); len(p.Answer) > 0 || p.Failed != "" {
		v.Tab = 0
	}
}

// back closes whatever is open. up closes one thing, and goes to the row it was opened from.
func (v *View) back() { v.Detail, v.Page, v.top, v.from = nil, nil, 0, nil }

func (v *View) up() {
	if v.Detail != nil {
		v.Detail = nil
	} else if v.Page != nil {
		v.Page = nil
	} else {
		v.touched, v.Sel = false, 0 // let it follow again
	}
	if n := len(v.from); n > 0 {
		v.Sel, v.from = v.from[n-1], v.from[:n-1]
	}
	v.top = 0
}

// --- the panel

type span struct {
	text string
	col  RGB
	bold bool
}

// Row is one thing in the panel, over as many lines as it needs. Fact or Page is what it opens.
type Row struct {
	lines [][]span
	fact  *Fact
	page  *Page
	pick  bool
	url   string
}

func wrap(s string, n int) (out []string) {
	n = max(n, 4)
	line := ""
	for _, w := range strings.Fields(s) {
		for textWidth(w) > n { // longer than a line, such as an address
			if line != "" {
				out = append(out, line)
				line = ""
			}
			cut, used := 0, 0
			for i, r := range w {
				if used+width(r) > n {
					break
				}
				used += width(r)
				cut = i + len(string(r))
			}
			out = append(out, w[:cut])
			w = w[cut:]
		}
		if line != "" && textWidth(line)+1+textWidth(w) > n {
			out = append(out, line)
			line = ""
		}
		if line != "" {
			line += " "
		}
		line += w
	}
	if line != "" {
		out = append(out, line)
	}
	return
}

// para is text over several lines, with a mark before the first.
func para(mark string, markCol RGB, s string, col RGB, bold bool, w int) (out [][]span) {
	pad := strings.Repeat(" ", textWidth(mark))
	for i, l := range wrap(s, w-textWidth(mark)) {
		if i > 0 {
			mark = pad
		}
		out = append(out, []span{{mark, markCol, true}, {l, col, bold}})
	}
	return
}

func blank() Row { return Row{lines: [][]span{{}}} }

func (v *View) rows(p *Place, w int) (out []Row) {
	switch {
	case v.Detail != nil:
		return v.factRows(p, *v.Detail, w)
	case v.Page != nil:
		return v.pageRows(p, v.Page, w)
	case v.Tab == 0:
		return v.answerRows(p, w)
	case v.Tab == 2:
		for _, pg := range p.Pages {
			state := map[string]string{"waiting": "waiting", "reading": "reading…", "failed": "failed: " + pg.Why,
				"read": fmt.Sprintf("%d facts", pg.Facts)}[pg.State]
			if len(pg.Refused) > 0 {
				state += fmt.Sprintf(", %d refused", len(pg.Refused))
			}
			r := Row{pick: true, page: pg, url: pg.URL}
			r.lines = append(para("□ ", v.colour(pg.Title), pg.Title, ink, false, w), para("  ", dim, state, dim, false, w)...)
			out = append(out, r)
		}
		if len(out) == 0 {
			out = append(out, Row{lines: para("", dim, "No pages. This was put in by agents.", dim, false, w)})
		}
		return
	}
	open := p.open()
	for i, k := range p.Keys {
		head := Row{lines: para(fmt.Sprintf("%2d ", i+1), faint.mix(dim, .6), k, dim, false, w)}
		out = append(out, head)
		had := false
		add := func(f Fact, mark string, col, fg RGB, more string) {
			had = true
			out = append(out, Row{pick: true, fact: &f, lines: para("   "+mark+" ", col, f.name()+more, fg, f.Disputed, w)})
		}
		for _, f := range open {
			if fold(f.Key) != fold(k) {
				continue
			}
			if f.Disputed {
				add(f, "≠", amber, ink, "")
			} else {
				add(f, "◆", live, ink, "")
			}
		}
		for _, f := range p.sealed(k) {
			add(f, "▼", old[0], dim, "  "+f.Start+" to "+f.End)
		}
		seen := map[string]bool{}
		for _, f := range p.Struck {
			again := false // it may have turned out true after all
			for _, o := range p.Facts {
				again = again || fold(o.Key) == fold(f.Key) && fold(o.Value) == fold(f.Value) && o.Given == f.Given
			}
			if fold(f.Key) == fold(k) && !seen[f.name()] && !again {
				seen[f.name()] = true
				add(f, "×", red.times(.8), dim, v.unstruck(p, f))
			}
		}
		if !had {
			if p.Stage != "" {
				out[len(out)-1].lines = para(fmt.Sprintf("%2d ", i+1), faint, k, faint.mix(dim, .4), false, w)
			} else {
				out = append(out, Row{lines: [][]span{{{"   nothing found", faint.mix(dim, .4), false}}}})
			}
		}
	}
	if len(out) == 0 {
		out = append(out, Row{lines: para("", dim, "Nothing yet.", dim, false, w)})
	}
	return
}

// unstruck says what a struck statement turned into, if the same people gave it a condition.
func (v *View) unstruck(p *Place, f Fact) string {
	for _, o := range p.Facts {
		if fold(o.Key) == fold(f.Key) && fold(o.Value) == fold(f.Value) && o.Given != "" && f.Given == "" {
			return ", not in every case"
		}
	}
	return ", never true"
}

func (v *View) answerRows(p *Place, w int) (out []Row) {
	if p.Question != "" {
		out = append(out, Row{lines: para("", dim, p.Question, dim, false, w)}, blank())
	}
	if p.Failed != "" {
		return append(out, Row{lines: para("× ", red, p.Failed, ink, false, w)})
	}
	if len(p.Answer) == 0 {
		s := "No answer yet."
		if p.Question == "" {
			s = "Nobody asked about this. Press / to ask something."
		}
		return append(out, Row{lines: para("", dim, s, dim, false, w)})
	}
	step := 0
	for i, l := range p.Answer {
		mark, col := "", ink
		if l.Part == "steps" {
			if step++; step == 1 && i > 0 {
				out = append(out, blank())
			}
			mark = num(step) + " "
		}
		text := l.Text
		for _, n := range l.Cites {
			text += fmt.Sprintf(" [%d]", n)
		}
		if l.WorkedOut {
			text += " (worked out, not quoted)"
		}
		out = append(out, Row{lines: para(mark, live, text, col, false, w)})
	}
	if len(p.Missing) > 0 {
		out = append(out, blank())
		for _, m := range p.Missing {
			out = append(out, Row{lines: para("? ", amber, "Not settled: "+m, dim, false, w)})
		}
	}
	out = append(out, blank(), Row{lines: [][]span{{{"Based on", dim, true}}}})
	for i, s := range p.Rests {
		f, now := v.find(p, s)
		r := Row{pick: true, fact: f}
		col := dim.mix(ink, .5)
		text := s.Key + ": " + s.Value + parens(s.Given)
		if !now {
			text += " (no longer on record)"
			col = red
		} else if f.Disputed {
			text += " (pages disagree)"
		}
		if s.Unconfirmed {
			text += " (from an earlier reading, not found this time)"
			col = amber
		}
		r.lines = para(fmt.Sprintf("[%d] ", i+1), live, text, col, false, w)
		out = append(out, r)
	}
	return
}

func (v *View) find(p *Place, s Said) (*Fact, bool) {
	for _, f := range p.Facts {
		if f.End == "" && fold(f.Key) == fold(s.Key) && fold(f.Value) == fold(s.Value) && fold(f.Given) == fold(given(s.Given)) {
			return &f, true
		}
	}
	return &Fact{Key: s.Key, Value: s.Value, Given: given(s.Given), Short: givenShort(s.Given)}, false
}

func (v *View) factRows(p *Place, f Fact, w int) (out []Row) {
	out = append(out, Row{lines: para("", dim, f.Key, dim, false, w)}, Row{lines: para("", ink, f.Value, ink, true, w)})
	if f.Given != "" {
		out = append(out, Row{lines: para("when ", amber, f.Given, amber, false, w)})
	}
	state, col := "True now", live
	struck := true
	for _, x := range p.Facts {
		struck = struck && !(fold(x.Key) == fold(f.Key) && fold(x.Value) == fold(f.Value) && x.Given == f.Given)
	}
	switch {
	case struck:
		state, col = "Struck out"+v.unstruck(p, f), red
	case f.End != "":
		state, col = "True from "+f.Start+" to "+f.End, old[0]
		if f.By != "" {
			state += ", replaced by " + f.By
		}
	case f.Disputed:
		state, col = "Disputed", amber
		for _, o := range p.open() {
			if fold(o.Key) == fold(f.Key) && o.Given == f.Given && fold(o.Value) != fold(f.Value) {
				state += ": others say " + o.Value
			}
		}
	}
	out = append(out, Row{lines: para("", col, state, col, false, w)}, blank())
	seen := map[string]bool{}
	for _, h := range p.voices(f) {
		id := h.Who + "\x00" + h.Quote + fmt.Sprint(h.Never)
		if seen[id] {
			continue
		}
		seen[id] = true
		verb := h.At
		if h.Never {
			verb += ", took it back"
		} else if h.Ended {
			verb += ", says it ended"
		}
		r := Row{pick: h.URL != "", url: h.URL}
		r.lines = para("● ", v.colour(h.Who), h.Who+", "+verb, ink, false, w)
		if fold(h.Value) != fold(f.Value) {
			r.lines = append(r.lines, para("  ", dim, "in its words: "+h.Value, dim, false, w)...)
		}
		if h.Quote != "" && !h.Never {
			r.lines = append(r.lines, para("  ", dim, "“"+h.Quote+"”", dim.mix(ink, .45), false, w)...)
			if h.Because != "" {
				r.lines = append(r.lines, para("  when: ", amber, "“"+h.Because+"”", dim.mix(ink, .45), false, w)...)
			}
			r.lines = append(r.lines, para("  ", dim, h.URL, blue.times(.8), false, w)...)
		}
		out = append(out, r, blank())
	}
	return
}

func (v *View) pageRows(p *Place, pg *Page, w int) (out []Row) {
	out = append(out, Row{lines: para("□ ", v.colour(pg.Title), pg.Title, ink, true, w)},
		Row{pick: true, url: pg.URL, lines: para("", dim, pg.URL, blue.times(.8), false, w)})
	if pg.Chars > 0 {
		out = append(out, Row{lines: para("", dim, fmt.Sprintf("%d characters", pg.Chars), dim, false, w)})
	}
	out = append(out, blank())
	seen := map[string]bool{}
	for _, h := range p.Claims {
		if h.URL != pg.URL || h.Title != pg.Title || h.Never || h.SameAs != "" || seen[h.Quote+h.Key+h.Value] {
			continue
		}
		seen[h.Quote+h.Key+h.Value] = true
		f, _ := v.find(p, h.Said)
		r := Row{pick: true, fact: f, url: pg.URL}
		r.lines = append(para("◆ ", live, h.Key+": "+h.Value+parens(h.Given), ink, false, w), para("  ", dim, "“"+h.Quote+"”", dim, false, w)...)
		out = append(out, r)
	}
	for _, q := range pg.Refused {
		out = append(out, Row{lines: append(para("× ", red, "Refused: "+clean(q.Key)+" "+clean(q.Value), dim, false, w),
			para("  ", dim, "“"+clean(q.Quote)+"” isn't on the page", dim, false, w)...)})
	}
	return
}

// move goes to the next row that can be picked. In a text with none, it scrolls.
func (v *View) move(by int) {
	v.touched = true
	p := v.place()
	if p == nil {
		return
	}
	rows := v.rows(p, 60)
	for i := v.Sel + by; i >= 0 && i < len(rows); i += by {
		if rows[i].pick {
			v.Sel = i
			return
		}
	}
	v.top = max(0, v.top+by*2)
	if by < 0 {
		v.Sel = 0
	}
}

func (v *View) picked() *Row {
	if p := v.place(); p != nil {
		if rows := v.rows(p, 60); v.Sel < len(rows) && rows[v.Sel].pick {
			return &rows[v.Sel]
		}
	}
	return nil
}

func (v *View) enter() {
	r := v.picked()
	if r == nil {
		v.move(1)
		return
	}
	v.touched = true
	if r.fact != nil && v.Detail == nil {
		at := append(v.from, v.Sel)
		page := v.Page
		v.back()
		v.Detail, v.Page, v.Sel, v.from = r.fact, page, 0, at
	} else if r.page != nil {
		at := append(v.from, v.Sel)
		v.back()
		v.Page, v.Sel, v.from = r.page, 0, at
	}
}

func (v *View) tab(by int) {
	v.back()
	v.touched = true
	v.Tab, v.Sel = (v.Tab+by+len(tabs))%len(tabs), 0
}

// pointed is the lane and depth of whatever is picked.
func (v *View) pointed(p *Place) (int, int) {
	f := v.Detail
	if f == nil {
		if r := v.picked(); r != nil {
			f = r.fact
		}
	}
	if f == nil || !v.touched {
		return -1, 0
	}
	depth := 0
	for i, s := range p.sealed(f.Key) {
		if f.End != "" && s.Value == f.Value && s.End == f.End && s.Given == f.Given {
			depth = i + 1
		}
	}
	return p.key(f.Key), depth
}

func rule(c *Canvas, x, y, n int, title string) {
	c.text(x, y, n, title, dim, true)
	from := x + textWidth(title) + 1
	if title == "" {
		from = x
	}
	for i := from; i < x+n; i++ {
		c.text(i, y, 1, "─", faint, false)
	}
}

func (v *View) draw(c *Canvas, now float64) {
	if c.W < 30 || c.H < 10 {
		c.text(0, 0, c.W, "Make this window bigger", ink, false)
		return
	}
	v.header(c, now)
	wide := c.W >= 80
	feed := max(3, min(8, c.H/5))
	top, bottom := 2, c.H-feed-1
	p := v.place()
	pw := c.W
	if wide {
		pw = c.W / 2
	}
	switch {
	case p == nil:
		v.empty(c, top, bottom-top)
	case wide:
		l, d := v.pointed(p)
		v.scene(v.Focus).draw(c, 0, top, pw, bottom-top, v, p, l, d, now)
		v.panel(c, pw+1, top, c.W-pw-2, bottom-top, p, now)
	default: // the shell above, the panel below
		h := max(6, (bottom-top)*2/5)
		l, d := v.pointed(p)
		v.scene(v.Focus).draw(c, 0, top, pw, h, v, p, l, d, now)
		v.panel(c, 1, top+h, c.W-2, bottom-top-h, p, now)
	}
	v.feed(c, 1, bottom, c.W-2, feed)
	v.footer(c, now)
}

func (v *View) footer(c *Canvas, now float64) {
	y := c.H - 1
	if v.Typing {
		x := c.text(1, y, 5, "Ask: ", amber, true)
		s := string(v.Text)
		for textWidth(s) > c.W-x-3 { // keep the end in sight
			_, n := firstRune(s)
			s = s[n:]
		}
		x = c.text(x, y, c.W-x-2, s, ink, false)
		if int(now*2)%2 == 0 {
			c.text(x, y, 1, "█", amber, false)
		}
		return
	}
	keys := "/ ask  ↑↓ pick  enter open  ←→ panel  tab subject  o open page  space pause  q quit"
	if v.Detail != nil || v.Page != nil {
		keys = "esc back  ↑↓ pick  o open page in the browser  / ask  q quit"
	}
	if v.Paused {
		keys = "PAUSED  " + keys
	}
	x := 1
	if v.Note != "" {
		x = c.text(1, y, c.W-2, v.Note+"  ", amber, false)
	}
	c.text(x, y, c.W-x-1, keys, dim.times(.75), false)
}

func firstRune(s string) (rune, int) {
	for _, r := range s {
		return r, len(string(r))
	}
	return 0, 0
}

func (v *View) empty(c *Canvas, y, h int) {
	s := newScene()
	s.draw(c, 0, y, c.W, h, v, &Place{Name: ""}, -1, 0, 0)
	say := []string{"What do you want to find out?", "Press / and type a question about AWS."}
	if v.Running {
		say = []string{"Starting", ""}
	}
	for i, l := range say {
		c.text((c.W-textWidth(l))/2, y+h/2-1+i, textWidth(l), l, []RGB{ink, dim}[i], i == 0)
	}
}

func (v *View) header(c *Canvas, now float64) {
	x := c.text(1, 0, 10, "NAUTILUS ", amber, true) + 1
	state, col := fmt.Sprintf("chain intact, %d", v.Chain.N), green.times(.8)
	if v.Chain.Bad > 0 {
		state, col = fmt.Sprintf("CHAIN BROKEN at event %d", v.Chain.Bad), red
	}
	if v.Chain.N == 0 {
		state = ""
	}
	right := c.W - 1 - textWidth(state)
	c.text(right, 0, textWidth(state), state, col, v.Chain.Bad > 0)
	// The place on show comes first, then whichever fit.
	names := []string{}
	if v.Focus != "" {
		names = append(names, v.Focus)
	}
	rest := v.subjects()
	sort.SliceStable(rest, func(i, j int) bool { return v.World.Places[rest[i]].Beat > v.World.Places[rest[j]].Beat })
	for _, n := range rest {
		if n != v.Focus {
			names = append(names, n)
		}
	}
	for i, n := range names {
		room := right - x - 2
		if room < 6 {
			break
		}
		if i > 0 && textWidth(n) > room {
			c.text(x, 0, room, fmt.Sprintf("+%d more", len(names)-i), dim.times(.7), false)
			break
		}
		fg := dim
		if i == 0 {
			fg = ink
		}
		x = c.text(x, 0, min(room, 40), n, fg, i == 0) + 3
	}
	rule(c, 0, 1, c.W, "")
}

func (v *View) panel(c *Canvas, x, y, w, h int, p *Place, now float64) {
	at := x
	for i, t := range tabs {
		n := map[int]int{1: len(p.open()), 2: len(p.Pages)}[i]
		if n > 0 {
			t += " " + num(n)
		}
		col, on := dim.times(.8), i == v.Tab
		if on {
			col = live
		}
		at = c.text(at, y, x+w-at, t, col, on) + 3
	}
	if p.Stage != "" {
		s := p.Stage
		if s == "reading" {
			done := 0
			for _, pg := range p.Pages {
				done += int(b2f(pg.State == "read" || pg.State == "failed"))
			}
			s = fmt.Sprintf("reading, %d of %d done", done, len(p.Pages))
		}
		s = string([]rune("|/-\\")[int(now*8)%4]) + " " + s
		c.text(max(at, x+w-textWidth(s)), y, w, s, amber, true)
	}
	for i := x; i < x+w; i++ {
		c.text(i, y+1, 1, "─", faint, false)
	}
	y, h = y+2, h-2
	if h < 1 {
		return
	}
	rows := v.rows(p, w-1)
	// Keep what is picked in sight, or, while nobody is looking around, whatever is newest.
	from, to, total := 0, 0, 0
	for i, r := range rows {
		if i == v.Sel {
			from, to = total, total+len(r.lines)
		}
		total += len(r.lines)
	}
	if v.touched && v.Sel < len(rows) && rows[v.Sel].pick {
		v.top = min(max(v.top, to-h), from)
	}
	v.top = max(0, min(v.top, total-h))
	n := 0
	for i, r := range rows {
		for _, l := range r.lines {
			if n >= v.top && n < v.top+h {
				at := x + 1
				if v.touched && i == v.Sel && r.pick {
					c.text(x, y+n-v.top, 1, "▌", amber, true)
				}
				for _, s := range l {
					at = c.text(at, y+n-v.top, x+w-at, s.text, s.col, s.bold)
				}
			}
			n++
		}
	}
	if total > v.top+h {
		c.text(x+w-6, y+h-1, 6, "more ↓", amber.times(.8), false)
	}
}

func b2f(b bool) float64 {
	if b {
		return 1
	}
	return 0
}

func (v *View) feed(c *Canvas, x, y, w, h int) {
	rule(c, x-1, y, w+2, " As it happens")
	lines := v.Feed[max(0, len(v.Feed)-(h-1)):]
	for i, l := range lines {
		fade := .5 + .5*float64(i+1)/float64(len(lines))
		row := y + 1 + i
		col := kindColour[l.Kind]
		if l.Who != "" {
			who := v.colour(l.Who)
			p := c.text(x, row, 2, kindMark[l.Kind]+" ", who.times(fade), true)
			p = c.text(p, row, w/3, l.Who, who.times(fade), true) + 1
			c.text(p, row, x+w-p, l.Text, col.times(fade), false)
			continue
		}
		p := c.text(x+2, row, 2, kindMark[l.Kind]+" ", col.times(fade), true)
		c.text(p, row, x+w-p, l.Text, col.times(fade), false)
	}
}
