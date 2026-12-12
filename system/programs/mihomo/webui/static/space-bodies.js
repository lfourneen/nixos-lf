// Sun and red giant share a rotating sphere. Sample surface convection in
// three dimensions so small cells foreshorten smoothly at the limb.
const photosphere = `
vec3 furnace(vec2 q, float spin, float giant) {
  float r=length(q), aa=max(fwidth(r),.0008);
  vec2 dir=q/max(r,.0001);
  float z=sqrt(max(0.,1.-r*r));
  vec3 p=vec3(q,z);
  p.xy=turn(-.21)*p.xy;
  p.yz=turn(.125)*p.yz;
  p.xz=turn(spin)*p.xz;
  float h=max(r-1.,0.);
  vec3 crimson=mix(vec3(1.,.36,.045),vec3(1.,.105,.018),giant);
  vec3 radiance=crimson*(.19*exp(-h*3.1)+.55*exp(-h*13.)+.51*exp(-h*76.));
  if(r>.97 && r<1.94) {
    vec3 root=vec3(dir*3.3,seed+t*.058);
    float streams=fbm(root+6.4);
    float threads=fbm(vec3(dir*85.+streams*9.,h*6.-t*.33));
    float wind=(.22+2.*sq(streams))*sq(threads+.43);
    radiance*=.42+.81*wind;
    float edge=noise3(vec3(dir*170.,seed+t*.24));
    radiance+=vec3(1.,.58,.17)*bell((h-.004*edge)/.006)*(.45+.69*threads);
    // Plasma arches with paired footpoints. Each bundle has several
    // strands and a warmer, diffuse sheath.
    for(int i=0;i<10;i++) {
      float n=float(i), a=n*2.39996+.39+.15*sin(seed+n*42.);
      vec2 local=turn(-a)*dir;
      if(local.x<.95)continue;
      float radius=.029+.079*sq(.5+.5*sin(n*2.85+.4));
      float energy=.36+.64*sq(sin(t*.65+n));
      float skew=(.34+.61*sin(seed+n*3.))*(1.+1.47*h);
      float arc=length(vec2(local.y+skew*h,h*(.64+.24*energy)+.018));
      float x=arc+(.5-threads)*.043+sin(h*59.+t+n)*.0028;
      float skin=bell((x-radius)/.009)+.57*bell((x-radius*.81)/.004);
      float fan=bell((x-radius)/.027)*(.25+.9*streams);
      radiance+=crimson*(skin*1.35+.69*fan)*energy*wind*(.4+threads);
    }
  }
  if(r>1.+aa) return radiance;
  vec3 u=p*mix(13.,7.,giant)+seed;
  float broad=fbm(u);
  vec3 vortex=vec3(fbm(u+8.13),fbm(u.zxy-18.2),fbm(u.yzx+4.31))-.5;
  vec3 cell=p+vortex*.16;
  float pores=noise3(cell*153.+t*.09);
  float conv=fbm(cell*39.+seed+t*.054);
  float lanes=ridges(cell*64.+4.*broad-t*.09);
  float lace=abs(fbm(cell*16.-t*.14)-.52);
  float heat=sat(.42+.98*(broad-.5)+1.03*(conv-.5)+.31*(pores-.5)+.45*(lanes-.32));
  heat+=.24*exp(-lace*43.)*(.48+pores);
  float activity=ramp(.61,.84,fbm(p*5.+seed+3.8));
  float spots=ramp(.58,.85,fbm(cell*21.+.12))*activity;
  vec3 fire=mix(vec3(.65,.056,.01),vec3(1.6,.31,.025),ramp(.05,.43,heat));
  fire+=vec3(.9,.74,.18)*ramp(.34,.82,heat)+vec3(.69,.86,.63)*ramp(.69,1.03,heat);
  fire*=mix(vec3(1.23,1.33,1.10),vec3(1.07,.56,.43),giant);
  fire*=.56+.47*sqrt(z);
  fire*=1.-.87*ramp(.06,.56,spots);
  fire+=crimson*(.29*activity+.29*bell((1.-r)/.012));
  return mix(radiance,fire,ramp(1.+aa,1.-aa,r));
}`;

const giant = photosphere + `
void main(){
  vec2 p=coord(), q=p/.645;
  float r=length(q);
  vec3 sky=maskedSky(p,ramp(1.31,1.88,r));
  frag=vec4(sky+temper(furnace(q,t*.165,1.)),1.);
}`;

// Distances are measured in equatorial radii. Transform the viewing ray to
// the planet frame and intersect both the oblate surface and the ring plane.
const saturn = `
float ringDepth(float r){
  float c=ramp(1.22,1.31,r)*ramp(1.54,1.51,r);
  float b=ramp(1.518,1.531,r)*ramp(1.955,1.948,r);
  float a=ramp(2.018,2.028,r)*ramp(2.274,2.265,r);
  float gaps=1.-.88*bell((r-2.214)/.007)-.67*bell((r-2.252)/.003);
  float spokes=noise3(vec3(44.*r,1.,seed))*.19+noise3(vec3(141.*r,2.,seed))*.23;
  float grain=noise3(vec3(388.*r,3.,seed))*.17;
  float ripples=.047*sin(632.*r)+.036*sin(978.*r+sin(113.*r));
  float falloff=ramp(2.35,2.30,r)*ramp(1.08,1.24,r);
  float depths=(.22*c+b+.79*a)*(.53+spokes+grain+ripples)*gaps;
  return sat(depths+falloff*(.029+.035*sin(145.*r))+.32*bell((r-2.325)/.004));
}
// Wrap the distance in longitude so an oval can cross the texture seam.
vec2 oval(float longitude,float latitude,vec2 center) {
  vec2 d=vec2(2.*sin(.5*(longitude-center.x)),latitude-center.y);
  d.x+=.52*d.y;
  return d*vec2(4.55,22.);
}
vec3 bands(vec3 p,float spin) {
  p.xz=turn(spin)*p.xz;
  float polar=ramp(.84,1.,abs(p.y));
  float longitude=atan(p.x,p.z);
  float lat=p.y+.012*polar*cos(6.*longitude);
  // Deflect the zonal jets around long-lived, rotating storm systems.
  vec2 a=oval(longitude,lat,vec2(.37,-.48));
  vec2 b=oval(longitude,lat,vec2(-1.66,-.22))*.85;
  vec2 c=oval(longitude,lat,vec2(2.27,-.62))*1.23;
  vec2 cell=dot(a,a)<dot(b,b)?a:b;
  if(dot(c,c)<dot(cell,cell)) cell=c;
  float radius=length(cell);
  float wake=exp(-.42*radius*radius);
  float curl=sin(6.7*radius+2.*atan(cell.y,cell.x));
  lat+=wake*(.044*cell.x+.014*curl);
  float turbulence=fbm(vec3(p.x*8.,lat*41.,p.z*8.)+seed);
  float shear=fbm(vec3(p.x*4.,lat*18.,p.z*4.)+turbulence*1.42);
  lat+=.024*(shear-.5)+.019*(turbulence-.5);
  float belt=noise3(vec3(12.*lat,seed,3.));
  float ribbon=noise3(vec3(55.*lat,7.,seed));
  float trace=noise3(vec3(238.*lat,1.,seed));
  float f=sat(.50+.27*bell(lat*3.)-.51*polar+.36*(belt-.5)+.23*(ribbon-.5)+.115*(trace-.5));
  vec3 base=mix(vec3(.28,.30,.37),vec3(.73,.565,.40),ramp(-.05,.43,f));
  base=mix(base,vec3(1.,.89,.72),ramp(.36,.9,f));
  base+=vec3(.1,.085,.051)*bell((lat+.245)/.042);
  float storm=.26*bell(radius/.74)-.15*bell((radius-1.08)/.29)+.11*curl*wake;
  float filaments=.11*(noise3(vec3(p.x*10.,lat*108.,p.z*10.))-.5);
  base+=vec3(1.,.95,.88)*(storm+.24*(shear-.5)+.16*(turbulence-.52)+filaments);
  return base;
}
void main(){
  vec2 p=coord();
  vec2 q=turn(.373+roll)*p/.498;
  float s=.361, c=sqrt(1.-s*s), flatten=.905;
  float k=1./sq(flatten)-1.;
  float a=1.+k*s*s, b=-k*c*s*q.y;
  float det=b*b-a*(dot(q,q)+k*sq(c*q.y)-1.);
  float z=(-b+sqrt(max(0.,det)))/a;
  float disk=ramp(-2.3/unit,2.3/unit,det);
  vec3 v=vec3(q.x,c*q.y-s*z,s*q.y+c*z);
  vec3 sun=normalize(vec3(.97,-.49,.40));
  float r=length(vec2(q.x,q.y/s));
  float d=length(vec2(q.x,q.y/.96));
  // Exclude the whole annulus, including the Cassini division and faint F ring.
  float clear=ramp(1.095,1.36,d)*ramp(2.41,2.78,r);
  vec3 color=maskedSky(p,clear);
  color+=vec3(.087,.070,.045)*exp(-max(0.,d-.82)*2.3);
  if(disk>0.) {
    vec3 n=normalize(v*vec3(1.,1./sq(flatten),1.));
    float light=dot(n,sun), mu=sat(dot(n,vec3(0.,-s,c)));
    float intersection=-v.y/sun.y;
    float shadow=intersection>0.?ringDepth(length(v+intersection*sun)):0.;
    float scatter=.04+.092*sq(1.-mu);
    vec3 albedo=bands(normalize(v),.44*t);
    vec3 day=albedo*pow(max(.0,light),.66)*(1.-.69*shadow);
    vec3 night=vec3(.029,.034,.049)*(.46+scatter*4.);
    vec3 limb=vec3(.72,.79,.9)*pow(1.-mu,5.)*(.012+.36*sat(light+.15));
    color=mix(color,day+night+limb+scatter*albedo*sat(light+.28),disk);
  }
  if(r>1.05 && r<2.35) {
    vec3 ice=vec3(q.x,0.,q.y/s);
    float edge=dot(ice,sun);
    vec3 offset=ice-edge*sun;
    float blocked=step(edge,0.)*ramp(1.035,.967,length(offset*vec3(1.,1./flatten,1.)));
    float visible=(q.y*c/s<z)?1.-disk:1.;
    float density=ringDepth(r);
    float tint=noise3(vec3(31.*r,3.,seed));
    vec3 dust=mix(vec3(.48,.399,.35),vec3(.944,.846,.694),.48*density+.44*tint);
    dust=mix(dust,vec3(.72,.70,.655),.41*ramp(2.,2.25,r));
    // Rotate material in the ring plane. The projected ellipse, gaps and
    // cast shadow stay fixed. Give narrow ringlets independent periods to
    // avoid winding a continuous texture into subpixel noise over time.
    float track=(floor(r*48.)+.5)/48.;
    vec2 orbit=turn(t*.58*pow(1.58/track,1.5))*ice.xz/r;
    float clumps=noise3(vec3(orbit*22.,r*124.+seed));
    float flecks=noise3(vec3(orbit*128.,r*333.));
    // Broad transient spokes sweep across the bright B ring.
    vec2 drift=turn(t*.44)*ice.xz/r;
    float angle=atan(drift.y,drift.x);
    float spoke=noise3(vec3(drift*9.,seed+1.45*r));
    float fan=sin(25.*angle+2.8*spoke+2.2*r);
    float streaks=bell((fan-.92)*4.)*ramp(.36,.85,spoke);
    float zone=ramp(1.46,1.67,r)*ramp(2.12,1.87,r);
    dust*=.97+.41*(clumps-.5)+.25*(flecks-.5)+zone*(.34*(spoke-.5)-.36*streaks);
    dust+=vec3(.20,.17,.12)*ramp(.72,.94,clumps)*flecks;
    dust*=1.-.92*blocked;
    color=mix(color,dust,visible*sat(density*1.06));
  }
  frag=vec4(color,1.);
}`;

const solar = photosphere + `
uniform vec4 orbit[8];
vec3 planet(vec2 q,int i,vec3 light){
  float r=length(q);
  vec3 n=vec3(q,sqrt(max(0.,1.-dot(q,q))));
  vec3 p=n;
  p.xy=turn(.22)*p.xy;
  p.xz=turn(t*(i==4?.42:.26)+float(i)*2.3)*p.xz;
  float humidity=fbm(p*vec3(8.,13.,8.)+seed);
  float lat=p.y+.032*(humidity-.5);
  float gas=noise3(vec3(28.*lat,seed,0.));
  float zonal=.74*gas+.26*noise3(vec3(94.*lat,seed,1.));
  vec3 albedo, rim=vec3(.4,.5,.68);
  if(i==2){
    float continents=fbm(p*3.4-2.);
    float clouds=ramp(.49,.72,fbm(p*vec3(8.,14.,8.)+humidity+t*.04));
    albedo=mix(vec3(.035,.24,.51),vec3(.24,.51,.29),ramp(.49,.54,continents));
    albedo=mix(albedo,vec3(.71,.52,.31),ramp(.56,.68,continents));
    albedo=mix(albedo,vec3(.93,.97,1.),max(clouds,ramp(.84,.97,abs(lat))));
    rim=vec3(.22,.6,1.);
  }else if(i==4 || i==5){
    albedo=mix(vec3(.52,.31,.185),vec3(.98,.854,.711),zonal);
    albedo*=.87+.18*humidity+.1*cos(34.*lat);
    if(i==4) {
      float storm=length((p-vec3(.42,.32,-.849))*vec3(4.,8.4,3.5));
      albedo=mix(albedo,vec3(.98,.82,.63),.69*bell((storm-1.19)/.32));
      albedo=mix(albedo,vec3(.93,.382,.166)*(.75+.47*humidity),ramp(1.1,.69,storm));
    }else albedo=mix(albedo,vec3(.87,.72,.51),.55);
  }else if(i>=6){
    albedo=(i==6?vec3(.47,.84,.89):vec3(.13,.35,.83))*(.87+.27*gas);
    rim=vec3(.36,.8,1.);
  }else {
    albedo=(i==1?vec3(1.,.75,.41):i==3?vec3(.87,.38,.19):vec3(.62,.55,.47));
    albedo*=.61+.63*humidity+.14*noise3(46.*p);
    rim=vec3(.91,.56,.24);
  }
  float l=dot(n,light);
  return albedo*(.108+1.04*pow(sat(l),.65))+
    rim*pow(1.-n.z,3.)*(.072+.65*sat(l+.27));
}
void main(){
  vec2 camera=coord(),p=turn(roll)*camera;
  float r=length(p),clear=ramp(.358,.49,r);
  // The nearest solid along the view ray wins. A planet's exclusion zone
  // travels with it before, during and after transits.
  float nearest=r<.267?sqrt(max(0.,.267*.267-r*r)):-100.;
  int hit=-1;
  vec2 local=vec2(0.);
  for(int i=0;i<8;i++){
    vec4 b=orbit[i];
    vec2 q=(p-b.xy)/b.w;
    float d=length(q);
    clear*=ramp(i==5?2.41:1.24,i==5?2.89:1.77,d);
    float z=b.z+sqrt(max(0.,1.-d*d))*b.w;
    if(d<=1.+1.5/(unit*b.w) && z>nearest){nearest=z;hit=i;local=q;}
  }
  vec3 scene=maskedSky(camera,clear);
  vec2 disk=turn(.21)*p;
  disk.y/=.53;
  float dist=length(disk);
  // A sparse asteroid belt between Mars and Jupiter.
  vec2 cell=turn(-.21*t)*disk*154.;
  vec2 id=floor(cell);
  float ast=hash(id);
  float rock=bell(length(fract(cell)-.5)*mix(3.9,10.,hash(id+16.)))*step(ast,.28);
  scene+=vec3(.73,.585,.424)*rock*bell((dist-.839)/.047)*.93*clear;
  scene+=temper(furnace(p/.267,t*.21,0.));
  if(hit>=0){
    vec4 b=orbit[hit];
    vec3 light=normalize(-b.xyz);
    vec3 coat=planet(local,hit,light);
    float edge=.76/(unit*b.w);
    scene=mix(scene,coat,ramp(1.+edge,1.-edge,length(local)));
  }
  vec4 b=orbit[5];
  vec2 q=turn(.38)*(p-b.xy)/b.w;
  float rr=length(vec2(q.x,q.y/.362));
  if(rr<2.29 && rr>1.25 && (q.y>0.||hit!=5) && (hit==5||b.z>nearest)){
    float opacity=.42+.29*sin(33.*rr)+.2*cos(51.*rr);
    opacity*=1.-bell((rr-1.98)/.061);
    scene=mix(scene,vec3(.81,.718,.574),opacity);
  }
  frag=vec4(scene,1.);
}`;

export const bodies = {saturn: {draw: saturn}, "red-giant": {draw: giant}, "solar-system": {draw: solar}};
