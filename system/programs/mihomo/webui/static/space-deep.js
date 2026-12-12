// Coordinates in the ray table are (swept angle, impact parameter).
// Its values are inverse Schwarzschild radii in units of 1/M.
export const lens = {draw: `
uniform vec2 rayStep;
uniform float observer, sinPitch;
uniform sampler2D uEscape;
const float shadow=.465, critical=5.196152423;
float inverseRadius(float angle,float impact){
  vec2 texel=vec2(angle,impact)/rayStep;
  // Manual interpolation preserves high precision even without
  // OES_texture_float_linear. Half floats quantize thin arcs into bands.
  ivec2 a=ivec2(texel);
  vec2 f=fract(texel);
  float lo=mix(texelFetch(uMaterial,a,0).r,texelFetch(uMaterial,a+ivec2(1,0),0).r,f.x);
  float hi=mix(texelFetch(uMaterial,a+ivec2(0,1),0).r,texelFetch(uMaterial,a+ivec2(1,1),0).r,f.x);
  return mix(lo,hi,f.y);
}
vec3 intersection(float entry,float impact,vec2 dir,float pass) {
  float u=inverseRadius(entry,impact);
  if(u<1./28. || u>1./6.) return vec3(0.);
  float radius=1./u, dist=radius/6.;
  float cosPitch=sqrt(1.-sq(sinPitch));
  float a=sin(entry), b=cos(entry);
  float azimuth=atan(sinPitch*dir.y*a+cosPitch*b,dir.x*a);
  // Frequency ratio for a circular emitter and a static observer in
  // geometric units. The horizontal impact sets the axial angular momentum.
  float lambda=impact*dir.x*cosPitch;
  float g=sqrt((1.-3.*u)/(1.-2./observer))/(1.-lambda*u*sqrt(u));
  float phase=azimuth+3.4*log(dist)-t*1.365*pow(dist,-1.5);
  vec2 along=vec2(cos(phase),sin(phase));
  float billow=fbm(vec3(along*3.,dist*4.1)+seed);
  float curl=.074*(billow-.48);
  float streaks=fbm(vec3(along*7.,(dist+curl)*12.));
  float filament=noise3(vec3(along*17.,(dist+curl*.53)*34.));
  float gas=.13+1.25*sq(.43*billow+.84*streaks+.32*filament);
  float light=3.6*pow(dist,-2.05)*pow(g,2.42)*gas;
  light*=ramp(6.,6.78,radius)*ramp(27.5,15.,radius);
  light*=mix(1.,.69,pass);
  float heat=sat(.96*pow(dist,-.79)*g);
  vec3 color=mix(vec3(1.,.196,.038),vec3(1.,.594,.244),heat);
  color=mix(color,vec3(1.,.907,.731),ramp(.64,1.1,heat));
  return light*color;
}
void main(){
  vec2 p=coord(), q=turn(.106+.014*sin(.085*t))*p;
  // A local camera direction alpha corresponds to b = r sin(alpha) /
  // sqrt(1-2/r). Reproject the escaping asymptote onto the far field.
  float r=max(.00001,length(q));
  float scale=observer/sqrt(1.-2./observer);
  float focal=shadow*sqrt(sq(scale/critical)-1.);
  float impact=scale*r/length(vec2(focal,r));
  vec2 dir=q/r;
  float band=length(q*vec2(.59,1./(.13+1.35*sinPitch)));
  float clear=ramp(1.16,1.62,r)*ramp(1.09,1.68,band);
  vec3 sky=vec3(0.);
  if(clear>0. && impact>critical){
    float ray=min(float(textureSize(uEscape,0).y-2),impact/rayStep.y);
    int row=int(ray);
    float exitAngle=mix(texelFetch(uEscape,ivec2(0,row),0).r,texelFetch(uEscape,ivec2(0,row+1),0).r,fract(ray));
    if(exitAngle>0. && impact<35.9){
      float offset=focal*tan(PI-exitAngle);
      sky=starsAt(p*(offset/r))*clear;
    } else sky=starsAt(p)*clear;
  }
  vec3 fire=vec3(0.);
  float edge=(r-shadow)/shadow;
  if(impact>.055 && impact<34.){
    // Integrate the angular footprint of each pixel where the lens or
    // edge-on foreground compresses many radial bands into one sample.
    float width=.28*scale*sq(focal)/(unit*pow(focal*focal+r*r,1.5));
    float da=.28/(unit*r);
    for(int i=0;i<3;i++){
      float delta=float(i)-1.;
      vec2 v=turn(delta*da)*dir;
      float angle=atan(sinPitch,sqrt(1.-sq(sinPitch))*v.y);
      float b=max(.04,impact+delta*width);
      vec3 beam=intersection(angle,b,v,0.);
      if(edge<1.1) beam+=intersection(angle+PI,b,v,1.);
      if(abs(edge)<.09) beam+=.32*intersection(angle+TAU,b,v,1.);
      fire+=beam/3.;
    }
  }
  float arc=pow(.51+.49*dir.x,2.);
  float brightness=.32+.86*arc;
  vec3 amber=vec3(1.,.539,.23);
  float photon=bell(edge*shadow*unit*.66);
  float glow=exp(-abs(edge)*32.)*.42+exp(-abs(edge)*6.)*.17;
  vec3 halo=amber*brightness*(glow+1.18*photon);
  float edgeOn=ramp(.48,.06,sinPitch);
  float haze=edgeOn*exp(-abs(q.y)*4.9)*ramp(2.44,0.,r);
  halo+=amber*(.42*haze+.082*bell((r-.66)/.48))*(.7+.61*dir.x);

  float wisps=fbm(vec3(q.x*3.-t*.1275,q.y*125.,seed));
  halo+=amber*.103*edgeOn*bell(q.y*6.)*ramp(2.34,.54,r)*wisps;
  // Direct rays can meet the near side before crossing the horizon.
  // Only that foreground light may appear inside the capture region.
  halo*=ramp(-.021,0.,edge);
  // Forward scattering along the foreground stream has a narrow core and
  // a softer envelope. It follows the projected disk as the camera tilts.
  float streak=q.y-sinPitch*(.62+.23*sq(q.x));
  fire+=amber*.35*edgeOn*bell(streak*13.)*ramp(1.96,.36,r)*sat(fire.r*1.7);
  fire+=vec3(1.,.706,.38)*.58*bell(streak*39.)*ramp(2.12,.53,r)*wisps*sat(fire.r*3.)*edgeOn;
  frag=vec4(sky+temper(fire+halo),1.);
}`};

// Sample tilted dipolar field lines in meridional sheets. The pulse moves
// outwards from each magnetic pole as the crust rotates under the camera.
export const pulsar = {draw: `
vec3 beams(vec2 q,vec3 pole){
  float along=dot(q,normalize(pole.xy));
  float depth=abs(along), side=dot(q,normalize(vec2(pole.y,-pole.x)));
  float tilt=sign(along);
  float s=depth-1.;
  float curvature=.095*sin(s*1.81-.8*t)*s;
  float x=side-tilt*curvature;
  float w=.029+.052*max(s,0.);
  float flux=noise3(vec3(8.*side,depth*6.-t*1.83,seed));
  float pulse=.69+.31*sin(10.*depth-4.33*t+tilt);
  float jet=bell(x/w)*(.84+.81*flux)+.38*bell(x/(3.*w));
  jet+=.34*bell((x-w*sin(17.*depth-3.*t))/(.32*w));
  jet*=.53+.68*fbm(vec3(side*83.,4.*depth-t*1.2,seed));
  jet*=ramp(.79,.98,depth)*ramp(3.5,1.,depth);
  return vec3(.265,.70,1.36)*jet*(pulse+.47);
}
vec3 field(vec2 q,vec3 axis){
  float r=length(q), density=0.;
  vec3 right=normalize(cross(axis,vec3(0.,0.,1.)));
  vec3 front=cross(right,axis);
  for(int j=0;j<9;j++){
    float angle=(float(j)+.5)*PI/9.+.19*t;
    vec3 az=cos(angle)*right+sin(angle)*front;
    vec3 normal=cross(axis,az);
    float z=-dot(q,normal.xy)/(sign(normal.z)*max(.07,abs(normal.z)));
    vec3 pos=vec3(q,z);
    float d=length(pos);
    if(d>2.9)continue;
    float cosine=dot(pos,axis)/max(.001,d);
    float apex=d/max(.001,1.-cosine*cosine);
    float band=apex*4.15;
    float lane=abs(fract(band)-.5);
    float signal=bell((lane-.045)*16.)+.46*bell(lane*3.3);
    float phase=fract(.55*cosine+.173*floor(band)+float(j)*.37-t*.22);
    density+=signal*ramp(3.13,1.1,apex)*(.065+.4*bell((phase-.5)*19.));
  }
  return vec3(.29,.51,1.)*density*ramp(.9,1.1,r);
}
void main() {
  vec2 p=coord(), q=p/.511;
  float r=length(q);
  float phase=t*1.17+seed*.14;
  vec3 axis=normalize(vec3(.27*cos(phase),-1.,.24+.33*sin(phase)));
  axis.xy=turn(-.31)*axis.xy;
  float across=abs(dot(q,normalize(vec2(axis.y,-axis.x))));
  vec3 sky=maskedSky(p,ramp(1.43,2.21,r)*ramp(.10,.48,across));
  vec3 light=vec3(.11,.297,.76)*(.67*bell((r-.8)/.78)+.57*exp(-abs(1.-r)*9.));
  if(r>1. && r<3.) light+=field(q,axis);
  if(r>1.) light+=beams(q,axis);
  float edge=max(.0001,fwidth(r));
  if(r<1.+edge){
    vec3 n=vec3(q,sqrt(max(0.,1.-dot(q,q))));
    vec3 v=n;
    v.xy=turn(.31)*v.xy;
    v.xz=turn(phase)*v.xz;
    float belt=fbm(v*6.+seed);
    vec3 shell=v*13.+.81*vec3(belt,fbm(v*6.),fbm(v.zxy*11.));
    float filaments=ridges(shell*2.2+.038*t);
    float crust=fbm(shell)+.32*noise3(shell*11.);
    float lattice=exp(-abs(filaments-.326)*43.);
    vec3 sheen=mix(vec3(.031,.15,.43),vec3(.37,.875,1.45),ramp(.40,.94,crust));
    sheen*=.59+.86*belt;
    float glow=pow(abs(dot(n,axis)),14.);
    sheen+=vec3(.24,.57,.99)*lattice*(.24+belt)+vec3(.35,.84,1.65)*glow;
    sheen*=.43+.8*n.z;
    sheen+=vec3(.65,1.28,1.9)*pow(1.-n.z,3.);
    sheen+=vec3(1.54,1.97,2.7)*pow(abs(dot(n,axis)),87.);
    if(axis.z*dot(q,axis.xy)>0.)sheen+=beams(q,axis);
    light=mix(light,sheen,ramp(1.+edge,1.-edge,r));
  }
  light+=vec3(.53,1.,1.6)*exp(-abs(r-1.)*47.);
  frag=vec4(sky+temper(light),1.);
}`};


// The arms, extinction lanes and star-forming knots are in galactic
// coordinates. Store them face-on, then project at the viewing inclination.
const galaxy = {
  bake: `
void main(){
  vec2 p=(gl_FragCoord.xy/size-.5)*3.;
  float r=length(p);
  if(r>1.46){frag=vec4(0.);return;}
  vec3 k=vec3(p,seed);
  float broad=fbm(k*4.8);
  float drift=fbm(k*16.+broad*3.);
  float grain=fbm(k*62.);
  float dust=fbm(k*35.+drift*1.9);
  float phase=atan(p.y,p.x)-3.67*log(.13+r)+.77*(broad-.5)+.34*(drift-.5);
  float arm=pow(.5+.5*cos(phase*2.),7.);
  float branch=pow(.5+.5*cos(phase*4.+1.7*drift+2.*r),4.);
  float scallop=.69*arm+.34*branch;
  float gas=(.1+.95*scallop)*pow(sat(1.9*grain+.73*broad-.72),2.);
  float filaments=pow(.5+.5*cos(phase*2.+.66+1.23*(dust-.5)),8.);
  float shadow=sat(1.1*filaments+.47*branch)*ramp(.28,.65,dust);
  vec3 tint=mix(vec3(.115,.235,.59),vec3(.392,.764,1.38),drift);
  vec3 arms=tint*(gas*1.51+.125*scallop);
  float hydrogen=ramp(.63,.84,fbm(k*26.+drift*1.36))*scallop;
  arms+=vec3(1.73,.32,.47)*hydrogen;
  float stars=pow(hash(floor(gl_FragCoord.xy)),25.);
  float knots=ramp(.4,.79,grain)*scallop;
  arms+=vec3(1.05,1.15,1.39)*stars*(.12+.65*scallop+2.24*knots);
  float edge=ramp(1.42,.68,r)*(.36+.69*drift);
  vec3 bar=vec3(.63,.423,.304)*bell(length(p*vec2(2.6,5.2)));
  vec3 light=arms*ramp(.072,.36,r)+vec3(.17,.146,.23)*exp(-r*.9)+bar;
  light*=1.-.88*shadow;
  frag=vec4(temper(light*edge),shadow*edge);
}`,
  draw: `
void main() {
  vec2 p=coord();
  vec2 q=turn(.47)*p;
  vec2 uv=q/vec2(1.,.56);
  float r=length(uv);
  uv=turn(-t*.020/(.68+.46*r))*uv;
  vec4 arms=texture(uMaterial,.5+uv/3.);
  float extinction=arms.a;
  float d=length(q/vec2(1.,.76));
  float core=.27*exp(-4.*d)+1.86*exp(-d*12.)+2.4*exp(-d*29.);
  float bulge=exp(-d*6.)*(1.-.72*extinction);
  float bright=pow(hash(floor(uv*1274.)),28.);
  vec3 colors=arms.rgb*(.86+.22*bright);
  colors+=vec3(.99,.645,.315)*.43*bulge;
  colors+=temper(vec3(1.,.814,.566)*core*(1.-.83*extinction));
  colors+=vec3(.83,.69,.57)*bright*bulge*.33;
  // Enlarge the nuclear disk for legibility at dashboard scale.
  vec2 nucleus=turn(-.19)*q;
  float sizeBH=.029;
  float shadow=length(nucleus)/sizeBH;
  float torus=length(nucleus*vec2(1.,3.7))/sizeBH;
  float arc=length(nucleus*vec2(1.,1.21))/sizeBH;
  float flare=bell(nucleus.y/.009)*bell(nucleus.x/.21);
  float lensed=bell((arc-1.46)/.24)+.55*bell((shadow-1.11)/.085);
  float grain=noise3(vec3(19.*nucleus,torus*13.-.52*t));
  vec3 luminous=vec3(1.,.673,.27)*(lensed+bell((torus-1.97)/.73))*(1.29+.76*grain);
  luminous+=vec3(1.22,.79,.44)*(flare+.45*bell(shadow/4.9));
  colors=colors*ramp(1.05,2.27,shadow)+temper(luminous)*ramp(.92,1.07,shadow);
  colors+=vec3(1.28,.75,.31)*bell((nucleus.y-.003-1.65*sq(nucleus.x))/.0028)*bell(nucleus.x/.063);
  // Young stars orbit at different speeds on the same disk.
  vec2 field=turn(-.03*t/(.14+r))*uv*78.;
  vec2 id=floor(field);
  float key=hash(id);
  float knot=bell(length(fract(field)-.5)*6.6)*step(.90,key)*ramp(.155,.58,arms.b);
  colors+=vec3(.71,.84,1.)*knot*(1.+.41*sin(t*3.4+key*48.));
  vec3 sky=starsAt(p)*ramp(.085,.6,r)*(.19+.81*ramp(.35,1.2,r));
  frag=vec4(sky+colors,1.);
}`,
};

const nebula = {
  bake: `
void main(){
  vec2 p=(gl_FragCoord.xy/size-.5)*3.;
  float edge=ramp(1.46,.83,length(p*vec2(.98,1.)));
  if(edge<=.0){frag=vec4(0.);return;}
  vec3 k=vec3(p,seed);
  vec3 shift=vec3(fbm(k*2.05+18.),fbm(k*2.33+1.),fbm(k*2.7))-.5;
  vec3 body=vec3(p*2.03,seed)+1.52*shift;
  float ridged=ridges(body*2.1);
  float curl=fbm(body*3.+.67*ridged);
  float strand=fbm(body*23.+2.7*curl);
  float ring=length((p+shift.xy*.44)*vec2(.88,1.07));
  float arch=bell((ring-.683)/.38);
  vec3 light=vec3(0.);
  float remain=1.;
  // March through mottled ionized gas. Nearer carbon-rich ridges absorb
  // the hot blue inner layers, leaving amber ionization fronts.
  for(int i=0;i<12;i++){
    float h=float(i)*.113;
    vec3 v=body+vec3(.21*h,-.12*h,h);
    float billow=noise3(v*2.1+1.4*curl);
    float f=.49*billow+.25*noise3(v*5.6+.76*ridged)+.16*curl+.10*strand;
    f+=.16*arch-.057*sq(h-.64);
    float dense=ramp(.61,.83,f);
    float dust=dense*ramp(.85,.11,h);
    float front=bell((f-.652)*27.);
    float back=bell((f-.52)*8.);
    vec3 oxygen=mix(vec3(.059,.12,.335),vec3(.081,.694,.852),sat(1.24*curl));
    vec3 hydrogen=mix(vec3(.495,.094,.102),vec3(1.02,.626,.246),strand);
    vec3 emission=oxygen*back*.122+hydrogen*dense*.073;
    emission+=vec3(1.25,.646,.24)*front*(.048+.12*strand)*ramp(.96,.3,h);
    light+=emission*remain;
    remain*=exp(-.52*dust-.075*dense);
  }
  float fine=.42+.87*strand;
  float knots=ramp(.52,.87,curl)*ramp(.26,.79,strand);
  light*=fine*(.36+.94*arch)+knots*.59;
  light+=vec3(.41,.095,.09)*knots;
  float hollow=bell((ring-.25)/.34);
  light+=vec3(.142,.43,.69)*hollow*remain*sq(1.7*curl);
  frag=vec4(temper(edge*light*1.52),edge*(1.-remain));
}`,
  draw: `
vec3 protostar(vec2 p,vec2 pos,float radius,vec3 color){
  vec2 q=(p-pos)/radius;
  float d=length(q);
  float spokes=exp(-min(abs(q.x),abs(q.y))*3.)*exp(-d*.24);
  return color*(1.5*bell(d)+.57*spokes+.52*exp(-d*.22)+.16*exp(-d*.062));
}
void main(){
  vec2 p=coord();
  vec2 q=turn(.26)*p;
  vec4 neb=texture(uMaterial,.5+q/3.);
  float dist=length(q);
  vec3 sky=starsAt(p)*(1.-.91*neb.a);
  vec3 clouds=neb.rgb*(.48+.48*bell(length(q)*1.07))*(.74+.26*bell(q.y*.91));
  if(dist<1.49){
    vec3 drift=vec3(2.56*q,t*.029+seed);
    float streams=fbm(drift);
    float wave=ridges(drift*6.3+streams*2.);
    clouds*=.72+.53*wave;
    vec3 sparkle=protostar(q,vec2(.086,-.051),.007,vec3(.65,.88,1.));
    sparkle+=protostar(q,vec2(-.27,.22),.0038,vec3(.98,.64,.33));
    sparkle+=protostar(q,vec2(.39,.18),.005,vec3(.67,.86,1.));
    sparkle+=protostar(q,vec2(.14,-.31),.004,vec3(.99,.75,.47));
    vec2 group=turn(.12)*q*38.;
    vec2 id=floor(group);
    float star=hash(id+seed);
    float twinkle=.78+.22*sin(5.*t+37.*star);
    float light=bell(length(fract(group)-.5)*8.)*step(.908,star)*twinkle;
    vec3 cluster=mix(vec3(.51,.82,1.),vec3(1.,.704,.44),star)*light;
    clouds+=cluster*ramp(1.27,.47,dist)*(1.-neb.a);
    clouds+=sparkle*(.86+.14*sin(t*2.6));
    clouds+=vec3(.13,.36,.62)*ramp(1.28,.22,dist)*sq(streams)*(1.-neb.a);
  }
  frag=vec4(sky+clouds,1.);
}`,
};

export const deepSky = {"milky-way": galaxy, nebula};
