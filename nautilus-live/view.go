package main

import (
	"fmt"
	"math"
	"path/filepath"
	"strings"
)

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
}

func newView(path string) *View {
	return &View{World: newWorld(), Scenes: map[string]*Scene{}, Follow: true, Path: path, Pace: .5}
}

func (v *View) scene(name string) *Scene {
	s := v.Scenes[name]
	if s == nil {
		s = newScene()
		v.Scenes[name] = s
	}
	return s
}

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
	v.World.apply(e, was)
	lines := tell(e)
	v.Feed = append(v.Feed, lines...)
	if len(v.Feed) > 500 {
		v.Feed = append([]Line(nil), v.Feed[len(v.Feed)-500:]...)
	}
	name := clean(e.Entity)
	if name == "" {
		return
	}
	if v.Follow || v.Focus == "" {
		v.Focus = name
	}
	s := v.scene(name)
	n := len(v.World.Places[name].chambers())
	if shown {
		for _, said := range e.Said {
			s.claim(v.colour(clean(said.Who)), now)
		}
		for _, l := range lines {
			switch l.Kind {
			case "sealed":
				if n > s.lastCount {
					s.grow = now + .75 // once the claims have landed
				}
			case "struck":
				s.burst(now + .75)
			case "disputed", "settled", "opened":
				s.flash = now + .75
				s.flashCol = kindColour[l.Kind]
			case "read":
				s.dig = now
			}
		}
	}
	s.lastCount = n
}

var kindColour = map[string]RGB{"said": ink, "opened": blue, "disputed": amber, "settled": green, "sealed": {214, 170, 224},
	"struck": red, "read": {255, 240, 190}, "note": dim}
var kindMark = map[string]string{"said": "●", "opened": "+", "disputed": "≠", "settled": "=", "sealed": "▣", "struck": "×", "read": "◌", "note": "·"}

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
		v.next = math.Max(v.next, now-.25) + pace
	}
}

func (v *View) turn(by int) {
	names := v.World.Order
	if len(names) == 0 {
		return
	}
	at := 0
	for i, n := range names {
		if n == v.Focus {
			at = i
		}
	}
	v.Focus, v.Follow = names[(at+by+len(names))%len(names)], false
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
	wide := c.W >= 72
	feed := max(4, min(12, c.H/3))
	top, bottom := 2, c.H-feed-2
	pw := c.W
	if wide {
		pw = c.W * 11 / 20
	}
	p := v.World.Places[v.Focus]
	if p == nil {
		c.text(2, top+1, c.W-4, "Nothing yet. Waiting for "+filepath.Base(v.Path), dim, false)
	} else {
		v.scene(v.Focus).draw(c, 0, top, pw, bottom-top, p, now)
		if wide {
			v.facts(c, pw+1, top, c.W-pw-2, bottom-top, p)
		} else {
			c.text(1, top, pw-2, fmt.Sprintf("%d true, %d sealed", len(p.open()), len(p.chambers())), dim, false)
		}
	}
	v.feed(c, 1, bottom, c.W-2, feed, now)
	keys := "q quit   space pause   ←→ place   f follow   r replay   +- speed"
	if v.Paused {
		keys = "PAUSED   " + keys
	}
	if v.Note != "" {
		keys = v.Note + "   " + keys
	}
	c.text(1, c.H-1, c.W-2, keys, faint.mix(dim, .5), false)
}

func (v *View) header(c *Canvas, now float64) {
	x := c.text(1, 0, 10, "Nautilus ", amber, true) + 1
	state, col := fmt.Sprintf("chain intact, %d", v.Chain.N), green
	if v.Chain.Bad > 0 {
		state, col = fmt.Sprintf("CHAIN BROKEN at event %d", v.Chain.Bad), red
	}
	if v.Chain.N == 0 {
		state, col = "waiting", dim
	}
	right := c.W - 1 - textWidth(state)
	c.text(right, 0, textWidth(state), state, col, v.Chain.Bad > 0)
	// The place on show comes first, then whichever fit.
	names := []string{}
	if v.Focus != "" {
		names = append(names, v.Focus)
	}
	for _, n := range v.World.Order {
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
			c.text(x, 0, room, fmt.Sprintf("+%d more", len(names)-i), faint.mix(dim, .5), false)
			break
		}
		glow := math.Max(0, 1-(now-v.World.Places[n].Beat)/3)
		fg := dim.mix(ink, glow)
		if i == 0 {
			fg = ink
		}
		x = c.text(x, 0, min(room, 32), n, fg, i == 0) + 2
	}
	rule(c, 0, 1, c.W, "")
}

func (v *View) facts(c *Canvas, x, y, w, h int, p *Place) {
	open, ch := p.open(), p.chambers()
	end := y + h
	rule(c, x, y, w, "True now")
	y++
	// A fact goes on one line if it fits. Several values of one thing go under its name.
	var rows []func(y int)
	for i, f := range open {
		mark, col := "+", blue
		if f.Disputed {
			mark, col = "≠", amber
		}
		first := i == 0 || open[i-1].Key != f.Key
		alone := first && (i == len(open)-1 || open[i+1].Key != f.Key) && textWidth(f.Key)+textWidth(f.name())+3 <= w
		if first && !alone {
			rows = append(rows, func(y int) { c.text(x, y, w, f.Key, dim, false) })
		}
		rows = append(rows, func(y int) {
			at := c.text(x, y, 2, mark+" ", col, true)
			if alone {
				at = c.text(at, y, w-2, f.Key+" ", dim, false)
			}
			c.text(at, y, x+w-at, f.name(), ink, f.Disputed)
		})
	}
	room := h - 2
	if len(ch) > 0 {
		room = max(3, min(len(rows), h-3-min(len(ch), h/3)))
	}
	for i, row := range rows {
		if i >= room-1 && len(rows) > room {
			c.text(x, y, w, fmt.Sprintf("  and more, %d in all", len(open)), dim, false)
			y++
			break
		}
		row(y)
		y++
	}
	if len(open) == 0 {
		c.text(x, y, w, "  nothing", dim, false)
		y++
	}
	if len(ch) == 0 || y+2 >= end {
		return
	}
	y++
	rule(c, x, y, w, fmt.Sprintf("Sealed, %d deep", len(ch)))
	y++
	s := v.scene(p.Name)
	for i, layer := range ch {
		for j, f := range layer.Facts {
			if y >= end {
				return
			}
			if y == end-1 && (i < len(ch)-1 || j < len(layer.Facts)-1) {
				c.text(x, y, w, fmt.Sprintf("  and deeper, %d more", len(ch)-i), dim, false)
				return
			}
			mark := "  "
			if j == 0 {
				mark = "■ "
			}
			at := c.text(x, y, 2, mark, s.hue(layer.At, len(ch)).times(1.05), true)
			span := " " + f.Start + "–" + f.End
			if f.Start == f.End {
				span = " " + f.End
			}
			left := w - 2 - textWidth(span)
			if left < 12 {
				left, span = w-2, ""
			}
			c.text(at, y, left, f.name(), pearl.times(.85), false)
			c.text(x+w-textWidth(span), y, textWidth(span), span, dim.times(.8), false)
			y++
		}
	}
}

func (v *View) feed(c *Canvas, x, y, w, h int, now float64) {
	rule(c, x-1, y, w+2, " As it happens")
	// Who has been talking, on the same line.
	at := x + 15
	for i := len(v.World.Names) - 1; i >= 0; i-- {
		n := v.World.Names[i]
		label := fmt.Sprintf(" %s %d ", n, v.World.Agents[n].Said)
		if at+textWidth(label) > x+w {
			break
		}
		glow := math.Max(.35, 1-(now-v.World.Agents[n].Beat)/2.5)
		at = c.text(at, y, textWidth(label), label, v.colour(n).times(glow), glow > .6) + 1
	}
	lines := v.Feed[max(0, len(v.Feed)-(h-1)):]
	for i, l := range lines {
		fade := .45 + .55*float64(i+1)/float64(len(lines))
		row := y + 1 + i
		col := kindColour[l.Kind]
		if l.Who != "" {
			who := v.colour(l.Who)
			p := c.text(x, row, 2, kindMark[l.Kind]+" ", who.times(fade), true)
			p = c.text(p, row, w/3, l.Who+" ", who.times(fade), true)
			c.text(p, row, x+w-p, l.Text, col.times(fade), false)
			continue
		}
		p := c.text(x+2, row, 2, kindMark[l.Kind]+" ", col.times(fade), true)
		c.text(p, row, x+w-p, l.Text, col.times(fade), false)
	}
}

func (v *View) title() string { return strings.TrimSpace("Nautilus " + v.Focus) }
