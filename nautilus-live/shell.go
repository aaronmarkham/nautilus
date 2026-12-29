package main

import (
	"math"
	"math/rand"
)

// The colours of a vector display: pure lines on black.
var (
	sea   = RGB{0, 0, 0}
	ink   = RGB{235, 240, 250}
	dim   = RGB{130, 142, 170}
	faint = RGB{52, 60, 92}
	web   = RGB{46, 70, 200} // where nothing is known yet
	live  = RGB{0, 220, 255}
	amber = RGB{255, 210, 40}
	red   = RGB{255, 60, 70}
	green = RGB{60, 255, 120}
	blue  = RGB{90, 170, 255}
)

var agentColours = []RGB{{255, 110, 200}, {90, 255, 190}, {255, 160, 60}, {170, 130, 255}, {200, 255, 80}, {120, 200, 255}, {255, 130, 120}, {240, 240, 140}}
var old = []RGB{{190, 90, 255}, {150, 80, 240}, {120, 70, 215}, {96, 62, 190}, {80, 55, 165}}

const (
	turn  = 2 * math.Pi
	shrnk = .60 // how much smaller each turn of the shell is
	deep  = 5   // turns drawn
	lip   = .42 // where the mouth is, in radians below the right
)

// Shot is a claim on its way from a page to its lane. Shard is a bit of one that was struck out.
type Shot struct {
	page string
	lane int
	col  RGB
	born float64
}
type Shard struct {
	lane              int
	a, v, spin, born_ float64
	col               RGB
}

// Scene is what is moving in one place, apart from what is true of it.
type Scene struct {
	shots  []Shot
	shards []Shard
	flash  map[int]float64 // lane, when it last changed
	tint   map[int]RGB
	sink   map[int]float64 // lane, when its value last went down a turn
	dig    float64
}

func newScene() *Scene {
	return &Scene{flash: map[int]float64{}, tint: map[int]RGB{}, sink: map[int]float64{}, dig: -99}
}

func (s *Scene) shoot(page string, lane int, col RGB, now float64) {
	s.shots = append(s.shots, Shot{page, lane, col, now})
}

func (s *Scene) light(lane int, col RGB, now float64) { s.flash[lane], s.tint[lane] = now, col }

func (s *Scene) burst(lane int, now float64) {
	for i := 0; i < 16; i++ {
		s.shards = append(s.shards, Shard{lane, rand.Float64() * turn, .25 + rand.Float64()*.6, rand.Float64() * 9, now, red})
	}
}

// Web is where things are on the screen. A lane is one thing to know. The outermost turn is what is
// true now, and what used to be true lies further in along the same lane.
type Web struct {
	cx, cy, r float64
	lanes     int
}

func newWeb(x0, y0, w, h, lanes int) Web {
	pw, ph := float64(w*2), float64(h*4)
	// The spiral reaches 1 at the lip and gets smaller as it goes round, so its middle is off centre.
	r := math.Min((pw-22)/1.80, (ph-10)/1.66)
	return Web{float64(x0*2) + pw/2 + 4 - r*.10, float64(y0*4) + ph/2 + r*.0, r, max(lanes, 6)}
}

// at is a point: how far round, from 0 to 1, and how many turns in.
func (w Web) at(round, in float64) (float64, float64) {
	r := w.r * math.Pow(shrnk, in+round)
	a := -round*turn + lip
	return w.cx + r*math.Cos(a), w.cy + r*math.Sin(a)
}

func (w Web) middle(lane int, in float64) (float64, float64) {
	return w.at((float64(lane)+.5)/float64(w.lanes), in)
}

func (w Web) arc(c *Canvas, lane int, in float64, col RGB) {
	n := 5
	for i := 0; i < n; i++ {
		x0, y0 := w.at((float64(lane)+float64(i)/float64(n))/float64(w.lanes), in)
		x1, y1 := w.at((float64(lane)+float64(i+1)/float64(n))/float64(w.lanes), in)
		c.line(x0, y0, x1, y1, col)
	}
}

func (w Web) spoke(c *Canvas, lane int, from, to float64, col RGB) {
	x0, y0 := w.at(float64(lane)/float64(w.lanes), from)
	x1, y1 := w.at(float64(lane)/float64(w.lanes), to)
	c.line(x0, y0, x1, y1, col)
}

func (w Web) cell(c *Canvas, lane int, in float64, col RGB) {
	w.arc(c, lane, in, col)
	w.arc(c, lane, in+1, col)
	w.spoke(c, lane, in, in+1, col)
	w.spoke(c, lane+1, in, in+1, col)
}

// flipper is the bow tie from the old game: two triangles, turning.
func flipper(c *Canvas, x, y, size, a float64, col RGB) {
	p := func(da, r float64) (float64, float64) { return x + r*math.Cos(a+da), y + r*math.Sin(a+da) }
	ax, ay := p(.55, size)
	bx, by := p(-.55, size)
	dx, dy := p(math.Pi+.55, size)
	ex, ey := p(math.Pi-.55, size)
	c.line(ax, ay, bx, by, col)
	c.line(bx, by, ex, ey, col)
	c.line(ex, ey, dx, dy, col)
	c.line(dx, dy, ax, ay, col)
}

func diamond(c *Canvas, x, y, size float64, col RGB) {
	c.line(x-size, y, x, y-size, col)
	c.line(x, y-size, x+size, y, col)
	c.line(x+size, y, x, y+size, col)
	c.line(x, y+size, x-size, y, col)
}

// draw puts a place's shell in a box of characters. Picked is the lane and the depth to point at.
func (s *Scene) draw(c *Canvas, x0, y0, w, h int, v *View, p *Place, lane, depth int, now float64) {
	g := newWeb(x0, y0, w, h, len(p.Keys))
	open := map[int][]Fact{}
	for _, f := range p.open() {
		k := p.key(f.Key)
		open[k] = append(open[k], f)
	}
	// The empty web first, fading towards the middle.
	pulse := (now - s.dig) * 5 // a light goes down when somebody looks in
	for in := 0; in < deep; in++ {
		fade := math.Pow(.62, float64(in))
		if d := math.Abs(pulse - float64(in)); d < 1 {
			fade += 1.2 * (1 - d)
		}
		col := web.times(math.Min(1.25, fade))
		for l := 0; l < g.lanes; l++ {
			g.arc(c, l, float64(in), col)
			if l < len(p.Keys) || l == 0 {
				g.spoke(c, l, float64(in), float64(in+1), col.times(.8))
			}
		}
	}
	g.spoke(c, 0, 0, 1, live.times(.8)) // the lip
	for l := range p.Keys {
		// What has sunk, each in its own chamber.
		drop := 1 - math.Max(0, math.Min(1, (now-get(s.sink, l))/.9))
		for i, f := range p.sealed(p.Keys[l]) {
			if i >= deep-1 {
				break
			}
			g.cell(c, l, float64(i+1)-drop*drop, old[min(i, len(old)-1)])
			_ = f
		}
	}
	for l := range p.Keys {
		fs := open[l]
		if len(fs) == 0 {
			continue
		}
		col, fight := live, false
		for _, f := range fs {
			fight = fight || f.Disputed
		}
		if fight {
			col = red.mix(amber, .5+.5*math.Sin(now*7+float64(l)))
		}
		if d := now - get(s.flash, l); d >= 0 && d < .9 {
			col = s.tint[l].mix(col, d/.9).mix(RGB{255, 255, 255}, .5*(1-d/.9))
		}
		g.cell(c, l, 0, col)
		for i, f := range fs { // each value it has now
			at := (float64(i) + 1) / (float64(len(fs)) + 1)
			if f.Disputed { // they push each other about
				at += .13 * math.Sin(now*4+float64(i)*2.6)
				x, y := g.at((float64(l)+at)/float64(g.lanes), .42+.1*math.Cos(now*3+float64(i)*2))
				flipper(c, x, y, math.Max(2.5, g.r*.055), now*3*float64(1-2*(i%2)), amber.mix(red, float64(i%2)*.8))
				continue
			}
			x, y := g.at((float64(l)+at)/float64(g.lanes), .42)
			diamond(c, x, y, math.Max(1.5, g.r*.03), RGB{180, 250, 255})
		}
	}
	if lane >= 0 && lane < len(p.Keys) { // the claw
		g.cell(c, lane, float64(min(depth, deep-1)), amber)
		a, b := (float64(lane)+.12)/float64(g.lanes), (float64(lane)+.88)/float64(g.lanes)
		m := (a + b) / 2
		x0, y0 := g.at(a, 0)
		x1, y1 := g.at(a, -.13)
		x2, y2 := g.at(m, -.05)
		x3, y3 := g.at(b, -.13)
		x4, y4 := g.at(b, 0)
		c.line(x0, y0, x1, y1, amber)
		c.line(x1, y1, x2, y2, amber)
		c.line(x2, y2, x3, y3, amber)
		c.line(x3, y3, x4, y4, amber)
	}
	s.fly(c, x0, y0, h, g, v, p, now)
	for l := range p.Keys { // numbers round the rim, the same as in the list
		x, y := g.middle(l, -.24)
		col := dim
		if len(open[l]) == 0 {
			col = faint
		}
		if l == lane {
			col = amber
		}
		label := num(l + 1)
		cx, cy := int(x/2)-(len(label)-1)/2, int(y/4)
		if cx >= x0 && cx+len(label) <= x0+w && cy >= y0 && cy < y0+h {
			c.text(cx, cy, len(label), label, col, l == lane)
		}
	}
}

func get(m map[int]float64, k int) float64 {
	if v, ok := m[k]; ok {
		return v
	}
	return -99
}

// berth is where a page waits, down the left side.
func berth(x0, y0, h, i, n int) (float64, float64) {
	step := math.Min(9, float64(h*4-10)/float64(max(1, n)))
	return float64(x0*2) + 5, float64(y0*4) + 6 + step*float64(i)
}

func (s *Scene) fly(c *Canvas, x0, y0, h int, g Web, v *View, p *Place, now float64) {
	where := map[string]int{}
	for i, pg := range p.Pages {
		where[pg.Title] = i
		x, y := berth(x0, y0, h, i, len(p.Pages))
		col := v.colour(pg.Title)
		switch pg.State {
		case "waiting":
			col = faint
		case "failed":
			col = red.times(.6)
		case "reading": // a line goes down the page
			at := math.Mod(now*1.4+float64(i)*.3, 1) * 6
			c.line(x-2, y-3+at, x+2, y-3+at, RGB{255, 255, 255})
		}
		c.line(x-2, y-3, x+2, y-3, col)
		c.line(x+2, y-3, x+2, y+3, col)
		c.line(x+2, y+3, x-2, y+3, col)
		c.line(x-2, y+3, x-2, y-3, col)
	}
	keep := s.shots[:0]
	for _, t := range s.shots {
		age := (now - t.born) / .7
		if age >= 1 {
			continue
		}
		keep = append(keep, t)
		if age < 0 {
			continue
		}
		fx, fy := g.at((float64(t.lane)+.5)/float64(g.lanes), -.9) // agents come from outside
		if i, ok := where[t.page]; ok {
			fx, fy = berth(x0, y0, h, i, len(p.Pages))
		}
		tx, ty := g.middle(t.lane, .42)
		e := age * age * (3 - 2*age)
		x, y := fx+(tx-fx)*e, fy+(ty-fy)*e
		b := math.Max(0, e-.18)
		c.line(fx+(tx-fx)*b, fy+(ty-fy)*b, x, y, t.col.times(.7))
		flipper(c, x, y, math.Max(2.5, g.r*.05), now*14, t.col)
	}
	s.shots = keep
	left := s.shards[:0]
	for _, b := range s.shards {
		age := (now - b.born_) / 1.1
		if age >= 1 {
			continue
		}
		left = append(left, b)
		if age < 0 {
			continue
		}
		x, y := g.middle(b.lane, .42)
		d := g.r * b.v * age
		x, y = x+d*math.Cos(b.a), y+d*math.Sin(b.a)
		n := g.r * .05 * (1 - age)
		c.line(x-n*math.Cos(b.spin*age), y-n*math.Sin(b.spin*age), x+n*math.Cos(b.spin*age), y+n*math.Sin(b.spin*age), b.col.mix(amber, age).times(1-.5*age))
	}
	s.shards = left
}
