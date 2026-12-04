// Lightweight standalone data/geometry adapters; NOT OpenDB.
#pragma once
#include <algorithm>
#include <compare>
#include <functional>
#include <boost/graph/filtered_graph.hpp>
#include <boost/geometry.hpp>
#include <boost/geometry/geometries/register/point.hpp>
#include <boost/geometry/geometries/register/linestring.hpp>
#include <chrono>
#include <cmath>
#include <iostream>
#include <limits>
#include <map>
#include <set>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
#include "json.hpp"
using json = nlohmann::json;
namespace standalone {
inline auto started = std::chrono::steady_clock::now();
inline double limit_seconds = 300;
inline uint64_t expanded = 0;
inline size_t search_expanded = 0;
inline std::function<void()> snapshot = []{};
struct Timeout {};
struct SearchLimit {};
inline double seconds() { return std::chrono::duration<double>(std::chrono::steady_clock::now()-started).count(); }
inline void emit(json event) { event["seconds"] = seconds(); std::cout << event.dump() << std::endl; }
inline void checkpoint() { if (seconds() > limit_seconds) throw Timeout(); }
inline void visit() {
  ++expanded; ++search_expanded;
  if (search_expanded % 10000 == 0) { checkpoint(); emit({{"event","search_progress"},{"expanded",expanded},{"search_expanded",search_expanded}}); }
  // Bound pathological tree-search revisits; this is a standalone extension.
  if (search_expanded > 2000000) throw SearchLimit();
}
template<class... Args> std::string format(std::string text, const Args&... args) {
  size_t pos=0;
  auto add=[&](const auto& value){auto a=text.find('{',pos); if(a==std::string::npos)return; auto b=text.find('}',a); std::ostringstream s;s<<value;text.replace(a,b-a+1,s.str());pos=a+s.str().size();};
  (add(args),...); return text;
}
}
namespace fmt { using standalone::format; }
namespace utl {
constexpr int PAD=0;
class Logger {
 public:
  bool debugCheck(int,const char*,int) const { return false; }
  template<class... A> void report(const std::string& s,const A&... a) { standalone::emit({{"event","message"},{"message",standalone::format(s,a...)}}); }
  template<class... A> void info(int,int,const std::string& s,const A&... a) { report(s,a...); }
  template<class... A> void warn(int,int,const std::string& s,const A&... a) { report(s,a...); }
  template<class... A> void error(int,int,const std::string& s,const A&... a) { throw std::runtime_error(standalone::format(s,a...)); }
};
}
#define debugPrint(...) ((void)0)
namespace odb {
class Point {
 public:
  int px=0,py=0;
  Point()=default; Point(int x,int y):px(x),py(y){}
  int x()const{return px;} int y()const{return py;}
  void setX(int x){px=x;} void setY(int y){py=y;}
  auto operator<=>(const Point&)const=default;
  static int64_t squaredDistance(Point a,Point b){int64_t x=int64_t(a.px)-b.px,y=int64_t(a.py)-b.py;return x*x+y*y;}
};
class Rect {
 public:
  int xl=0,yl=0,xh=0,yh=0;
  Rect()=default; Rect(int a,int b,int c,int d):xl(std::min(a,c)),yl(std::min(b,d)),xh(std::max(a,c)),yh(std::max(b,d)){}
  Rect(Point a,Point b):Rect(a.x(),a.y(),b.x(),b.y()){}
  int xMin()const{return xl;} int yMin()const{return yl;} int xMax()const{return xh;} int yMax()const{return yh;}
  int dx()const{return xh-xl;} int dy()const{return yh-yl;}
  Point center()const{return {(xl+xh)/2,(yl+yh)/2};}
  void mergeInit(){xl=yl=std::numeric_limits<int>::max();xh=yh=std::numeric_limits<int>::min();}
  void merge(Point p){xl=std::min(xl,p.x());yl=std::min(yl,p.y());xh=std::max(xh,p.x());yh=std::max(yh,p.y());}
  void merge(Rect r){merge(Point(r.xl,r.yl));merge(Point(r.xh,r.yh));}
  void bloat(int d,Rect& out)const{out=Rect(xl-d,yl-d,xh+d,yh+d);}
  bool intersects(Rect r)const{return xl<=r.xh && xh>=r.xl && yl<=r.yh && yh>=r.yl;}
  auto operator<=>(const Rect&)const=default;
};
class Line: public std::vector<Point> {
 public: Line(Point a,Point b):std::vector<Point>{a,b}{}
  Point pt0()const{return at(0);} Point pt1()const{return at(1);}
  const std::vector<Point>& getPoints()const{return *this;}
};
class Polygon: public std::vector<Point> {
 public: using std::vector<Point>::vector; Polygon()=default;
  Polygon(const std::vector<Point>& p):std::vector<Point>(p){}
  Polygon(Rect r):std::vector<Point>{{r.xl,r.yl},{r.xl,r.yh},{r.xh,r.yh},{r.xh,r.yl},{r.xl,r.yl}}{}
  Rect getEnclosingRect()const{Rect r;r.mergeInit();for(auto p:*this)r.merge(p);return r;}
  const std::vector<Point>& getPoints()const{return *this;}
};
struct dbObject { int id=0; int getId()const{return id;} };
struct dbNet;
// All physical terminals use OpenROAD's COVER-to-COVER N-1 tree mode.
// This is routing semantics, independent of their displayed bump/pad kind.
struct dbITerm:dbObject {
  std::string name; Point point; double radius=0; dbNet* net=nullptr;
  dbITerm* getInst(){return this;}
  Rect getBBox()const{int r=std::ceil(radius);return {point.x()-r,point.y()-r,point.x()+r,point.y()+r};}
  dbNet* getNet()const{return net;} const std::string& getName()const{return name;}
};
struct dbNet:dbObject {
  std::string name;
  std::vector<dbITerm*> terms;
  int route_order=std::numeric_limits<int>::max();
  const std::string& getName()const{return name;}
};
struct dbTechLayer {int width=1,spacing=0; int getWidth()const{return width;} int getSpacing(int=0)const{return spacing;} std::string getName()const{return "RDL";} };
struct dbTechVia {};
struct dbTrackGrid {std::vector<int> xs,ys;const auto& getGridX()const{return xs;}const auto& getGridY()const{return ys;}};
struct dbBlock {dbTrackGrid tracks;std::vector<dbITerm*> terms;dbTrackGrid* findTrackGrid(dbTechLayer*){return &tracks;}double getDbUnitsPerMicron()const{return 1000;}};
template<class T> struct PtrLess {bool operator()(const T* a,const T* b)const{return a->getId()<b->getId();}};
template<class K,class V> using PtrMap=std::map<K*,V,PtrLess<K>>;
template<class K> using PtrSet=std::set<K*,PtrLess<K>>;
}
BOOST_GEOMETRY_REGISTER_POINT_2D(odb::Point,int,boost::geometry::cs::cartesian,px,py)
BOOST_GEOMETRY_REGISTER_LINESTRING(odb::Line)
BOOST_GEOMETRY_REGISTER_LINESTRING(std::vector<odb::Point>)
namespace boost::geometry::traits {
template<>struct tag<odb::Rect>{using type=box_tag;};
template<>struct point_type<odb::Rect>{using type=odb::Point;};
template<size_t C,size_t D>struct indexed_access<odb::Rect,C,D>{
  static int get(const odb::Rect&r){if constexpr(C==0)return D==0?r.xl:r.yl;else return D==0?r.xh:r.yh;}
  static void set(odb::Rect&r,int v){if constexpr(C==0){if constexpr(D==0)r.xl=v;else r.yl=v;}else{if constexpr(D==0)r.xh=v;else r.yh=v;}}
};
template<>struct tag<odb::Polygon>{using type=ring_tag;};
}
namespace std {template<>struct hash<odb::Point>{size_t operator()(odb::Point p)const{return (uint64_t(uint32_t(p.x()))<<32)^uint32_t(p.y());}};}
namespace pad {class RDLGui {public:template<class...A>void pause(A...){}void setRouter(void*){}void addSnap(odb::Point,odb::Point){}void zoomToSnap(bool){}void clearSnap(){}};}
namespace standalone {
struct FixedWire {
  odb::Point a;
  odb::Point b;
  std::string net;
  int width=1;
};
inline std::vector<odb::Rect> keepouts;
inline std::vector<FixedWire> fixed_wires;
inline double point_distance(odb::Point p,odb::Point a,odb::Point b){
  double x=double(b.x())-a.x(),y=double(b.y())-a.y();double den=x*x+y*y;
  double t=den?std::clamp(((p.x()-a.x())*x+(p.y()-a.y())*y)/den,0.,1.):0.;
  return std::hypot(p.x()-a.x()-t*x,p.y()-a.y()-t*y);
}
inline double edge_distance(odb::Point a,odb::Point b,odb::Point c,odb::Point d){
  if(boost::geometry::intersects(odb::Line(a,b),odb::Line(c,d)))return 0;
  return std::min({point_distance(a,c,d),point_distance(b,c,d),point_distance(c,a,b),point_distance(d,a,b)});
}
inline double segment_rect_distance(odb::Point a, odb::Point b, odb::Rect r) {
  auto inside=[&](odb::Point p){return p.x()>=r.xMin()&&p.x()<=r.xMax()&&p.y()>=r.yMin()&&p.y()<=r.yMax();};
  auto corner_dist=[&](odb::Point p){
    int x=std::clamp(p.x(),r.xMin(),r.xMax()), y=std::clamp(p.y(),r.yMin(),r.yMax());
    return std::hypot(double(p.x())-x,double(p.y())-y);
  };
  if(inside(a)||inside(b)) return 0;
  odb::Point corners[4]={{r.xMin(),r.yMin()},{r.xMin(),r.yMax()},{r.xMax(),r.yMin()},{r.xMax(),r.yMax()}};
  double best=std::min(corner_dist(a),corner_dist(b));
  for(auto p:corners) best=std::min(best,point_distance(p,a,b));
  if((a.x()<r.xMin()&&b.x()>r.xMax()||a.x()>r.xMax()&&b.x()<r.xMin()) &&
     std::max(a.y(),b.y())>=r.yMin()&&std::min(a.y(),b.y())<=r.yMax()) return 0;
  if((a.y()<r.yMin()&&b.y()>r.yMax()||a.y()>r.yMax()&&b.y()<r.yMin()) &&
     std::max(a.x(),b.x())>=r.xMin()&&std::min(a.x(),b.x())<=r.xMax()) return 0;
  return best;
}
}
