package main

import (
	"math"
	"math/rand"
)

var (
	sea   = RGB{9, 13, 24}
	ink   = RGB{226, 232, 240}
	dim   = RGB{124, 138, 160}
	faint = RGB{58, 70, 92}
	pearl = RGB{236, 224, 205}
	amber = RGB{255, 184, 76}
	red   = RGB{255, 96, 88}
	green = RGB{120, 222, 160}
	blue  = RGB{120, 190, 255}
	mouth = RGB{70, 42, 96}
	wall  = RGB{250, 244, 232}
)

// The colours of agents, and of what sank.
var agentColours = []RGB{{255, 158, 100}, {115, 218, 202}, {187, 154, 247}, {224, 175, 104}, {125, 207, 255}, {247, 118, 142}, {158, 206, 106}, {255, 199, 238}}
var nacre = []RGB{{228, 170, 150}, {222, 196, 142}, {164, 204, 160}, {130, 196, 204}, {146, 166, 224}, {190, 150, 214}, {222, 146, 178}}

const (
	body  = 130.0     // degrees the open chamber takes
	tight = 0.0030516 // ln 3 / 360: each turn is a third as wide
)

// Spark is something moving over the picture: a claim on its way in, or the bits of one that was struck out.
type Spark struct {
	x, y, vx, vy float64 // in shell widths from the middle
	col          RGB
	born, life   float64
	homing       bool
}

// Scene is how one place looks now, apart from what is true of it.
type Scene struct {
	grow      float64 // when the newest wall started closing
	dig       float64 // when somebody last looked in
	flash     float64
	flashCol  RGB
	sparks    []Spark
	colour    map[string]int // when a chamber closed, to its colour, so that it keeps it
	lastCount int
}

func newScene() *Scene {
	return &Scene{grow: -99, dig: -99, flash: -99, colour: map[string]int{}}
}

func (s *Scene) claim(col RGB, now float64) {
	for i := 0; i < 7; i++ {
		a := -.35 + rand.Float64()*.9
		s.sparks = append(s.sparks, Spark{x: 1.5 * math.Cos(a), y: -1.1 * math.Sin(a), col: col, born: now + float64(i)*.03, life: .9, homing: true})
	}
}

func (s *Scene) burst(now float64) {
	x, y := mouthAt()
	for i := 0; i < 26; i++ {
		a, v := rand.Float64()*2*math.Pi, .3+rand.Float64()*.9
		s.sparks = append(s.sparks, Spark{x: x, y: y, vx: v * math.Cos(a), vy: v * math.Sin(a), col: red, born: now, life: .9})
	}
}

func radius(a float64) float64 { return math.Exp(-tight * a) }

func mouthAt() (float64, float64) {
	t, r := (58.0+20)*math.Pi/180, (radius(58)+radius(58+360))/2
	return r * math.Cos(t), -r * math.Sin(t)
}

// each is how many degrees a sealed chamber takes: less when there are many, so that they all fit.
func each(n int) float64 { return math.Max(16, math.Min(62, 620/math.Max(1, float64(n)))) }

func (s *Scene) hue(at string, n int) RGB {
	i, ok := s.colour[at]
	if !ok {
		i = len(s.colour)
		s.colour[at] = i
	}
	return nacre[i%len(nacre)]
}

// draw paints the shell into a box of characters.
func (s *Scene) draw(c *Canvas, x0, y0, w, h int, p *Place, now float64) {
	ch := p.chambers()
	n := len(ch)
	// Oldest first when handing out colours, so that a chamber's colour doesn't depend on when we looked.
	for i := n - 1; i >= 0; i-- {
		s.hue(ch[i].At, n)
	}
	size := each(n)
	grown := math.Min(1, (now-s.grow)/1.1)
	grown = 1 - math.Pow(1-grown, 3)
	lit := (now - s.dig) / .22 // the light reaches one more chamber each time this counts up
	open := p.open()
	fight := 0
	for _, f := range open {
		if f.Disputed {
			fight++
		}
	}
	// It reaches .94 right, .62 left, .82 up and .47 down of the middle of the coil.
	ph := h * 2
	scale := math.Min(float64(w)/1.72, float64(ph)/1.4)
	cx, cy := float64(x0)+float64(w)/2-scale*.17, float64(y0*2)+float64(ph)/2+scale*.175
	for py := y0 * 2; py < (y0+h)*2; py++ {
		for px := x0; px < x0+w; px++ {
			// Two samples each way, or the thin walls would break up.
			var sum RGB
			hits := 0.0
			for k := 0; k < 4; k++ {
				dx, dy := (float64(px)+.25+.5*float64(k%2)-cx)/scale, (float64(py)+.25+.5*float64(k/2)-cy)/scale
				if col, ok := s.at(dx, dy, ch, size, grown, lit, fight, len(open), now); ok {
					sum = RGB{sum[0] + col[0], sum[1] + col[1], sum[2] + col[2]}
					hits++
				}
			}
			if hits > 0 {
				c.pixel(px, py, c.under(px, py).mix(sum.times(1/hits), hits/4))
			}
		}
	}
	s.fly(c, x0, y0, w, h, cx, cy, scale, now)
}

// at is the colour of the shell at a point, if there is any shell there.
func (s *Scene) at(dx, dy float64, ch []Chamber, size, grown, lit float64, fight, open int, now float64) (RGB, bool) {
	r := math.Hypot(dx, dy)
	if r < .012 || r > 1.02 {
		return RGB{}, false
	}
	t := math.Atan2(-dy, dx)*180/math.Pi - 20
	t = math.Mod(t+720, 360)
	// How far along the spiral this point is: the turn whose outer edge is just outside it.
	turn := math.Floor((-math.Log(r)/tight - t) / 360)
	a := t + 360*turn
	if a < 0 {
		return RGB{}, false
	}
	outer, inner := radius(a), radius(a+360)
	f := (r - inner) / (outer - inner) // 0 on the inside of the tube, 1 on the outside
	round := math.Sqrt(math.Max(0, 1-(2*f-1)*(2*f-1)))
	light := .42 + .62*round + .16*(f-.5)*(-dy/r+dx/r)
	edge := (1 - f) * (outer - inner)
	bend := a - 15*4*f*(1-f)*math.Min(1, 1.2) // walls bow towards the mouth
	n := len(ch)
	var col RGB
	if bend < body {
		// The open chamber, with what is true now moving about in it.
		glow := .5 + .5*math.Sin(dx*9+now*.9+math.Sin(dy*8-now*.7)*1.6)
		col = mouth.mix(RGB{128, 78, 150}, glow*.55)
		if open > 0 {
			col = col.mix(RGB{186, 130, 190}, .25*glow)
		}
		if fight > 0 {
			churn := math.Sin(dx*15+now*3.1+3*math.Sin(dy*11-now*2.3)) + math.Sin(dy*17-now*2.7+2*math.Sin(dx*9+now*1.9))
			col = col.mix(amber, math.Max(0, churn-.25)*.5).mix(red, math.Max(0, -churn-.5)*.55)
		}
		if d := now - s.flash; d >= 0 && d < .8 {
			col = col.mix(s.flashCol, .7*(1-d/.8))
		}
		col = col.times(.5 + .6*round)
	} else {
		at := (bend - body) / size
		if grown < 1 { // the newest is still being walled off, and pushes the others along
			at += 1 - grown
			if at < 1 && at < 1-grown {
				at = 0
			}
		}
		i := int(at)
		if i >= n {
			// No history this deep yet: only the outline of the coil.
			col = RGB{26, 34, 52}.times(.7 + .5*round)
			if edge < .012 {
				col = faint
			}
			return col, a < 1100
		}
		col = s.hue(ch[i].At, n).mix(pearl, .25+.2*math.Sin(f*9+a*.05)).times(light * math.Max(.5, 1-.035*float64(i)))
		if part := at - float64(i); part < 2.6/size || part > 1-1.6/size {
			col = wall.times(.6 + .4*round)
		}
		if float64(i) < lit && lit < float64(n)+4 {
			col = col.mix(RGB{255, 240, 190}, .55*math.Max(0, 1-(lit-float64(i))/4))
		}
	}
	if math.Abs(bend-body) < 2.2 && n > 0 {
		col = wall
	}
	if edge < .02 {
		col = wall.times(.75 + .25*light)
	}
	return col, true
}

func (s *Scene) fly(c *Canvas, x0, y0, w, h int, cx, cy, scale, now float64) {
	mx, my := mouthAt()
	keep := s.sparks[:0]
	for _, p := range s.sparks {
		age := (now - p.born) / p.life
		if age >= 1 {
			continue
		}
		keep = append(keep, p)
		if age < 0 {
			continue
		}
		for back := 0; back < 4; back++ { // a short tail
			t := age - float64(back)*.035
			if t < 0 {
				break
			}
			x, y := p.x+p.vx*t*p.life, p.y+p.vy*t*p.life+.5*t*t*(1-b2f(p.homing))
			if p.homing {
				e := t * t * (3 - 2*t)
				x, y = p.x+(mx-p.x)*e, p.y+(my-p.y)*e-.35*math.Sin(math.Pi*e)*(p.x-mx)*.5
			}
			px, py := int(cx+x*scale), int(cy+y*scale)
			if px < x0 || px >= x0+w || py < y0*2 || py >= (y0+h)*2 {
				continue
			}
			c.pixel(px, py, c.under(px, py).mix(p.col, (1-float64(back)*.27)*math.Min(1, 3*(1-age))))
		}
	}
	s.sparks = keep
}

func b2f(b bool) float64 {
	if b {
		return 1
	}
	return 0
}
