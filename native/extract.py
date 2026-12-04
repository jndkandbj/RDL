"""Reproducible source extraction. Originals in upstream/ are never edited.

Retains upstream routing queue/ripup, destination selection, graph construction,
Boost A* heuristic/search and RDLNet/RDLSegment bookkeeping. Replaces only the
database/GUI/geometry boundary and explicitly listed correctness extensions.
"""
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent


def body(text, signature, replacement):
    start = text.index(signature)
    opening = text.index('{', start)
    depth, end = 1, opening+1
    while depth:
        depth += (text[end] == '{')-(text[end] == '}')
        end += 1
    return text[:opening]+replacement+text[end:]


def strip_includes(text):
    return re.sub(r'^#include "(?!boost/)[^"\n]+"\s*$', '', text, flags=re.M)


def generate():
    out = ROOT/'generated'
    out.mkdir(exist_ok=True)
    for name in ('RDLRouter.h', 'RDLSegment.h', 'RDLNet.h'):
        text = strip_includes((ROOT/'upstream'/name).read_text(encoding='utf-8'))
        if name == 'RDLRouter.h':
            text = text.replace(' private:', ' public:')
            text = text.replace('  utl::Logger* logger_;', '''  odb::dbNet* active_net_ = nullptr;
  using WireTree=boost::geometry::index::rtree<std::pair<odb::Rect,size_t>,boost::geometry::index::quadratic<16>>;
  WireTree wire_tree_;
  std::vector<std::tuple<odb::Point,odb::Point,odb::dbNet*>> wires_;
  utl::Logger* logger_;''')
        (out/name).write_text(text, encoding='utf-8')

    net = strip_includes((ROOT/'upstream/RDLNet.cpp').read_text(encoding='utf-8'))
    segment = strip_includes((ROOT/'upstream/RDLSegment.cpp').read_text(encoding='utf-8'))
    segment = segment.replace('''  if (!hasNextTerminal() || !other->hasNextTerminal()
      || lhs_priority != rhs_priority) {
    return lhs_priority > rhs_priority;
  }
''', '''  if (!hasNextTerminal() || !other->hasNextTerminal()
      || lhs_priority != rhs_priority) {
    return lhs_priority > rhs_priority;
  }
  const auto lhs_order = getNet()->route_order;
  const auto rhs_order = other->getNet()->route_order;
  if (lhs_order != rhs_order) {
    return lhs_order > rhs_order;
  }
''')
    # Rectangular overlap preprocessing cannot be applied to circular terminals.
    segment = body(segment, 'void RDLSegment::preprocess(', '{ /* Circle connectivity is established by explicit routes. */ }')
    segment = body(segment, 'odb::Polygon RDLSegment::getEdgeObstruction(', '''{
      // Conservative capsule envelope; exact distances are used for legality.
      const double dx=double(pt1.x())-pt0.x(),dy=double(pt1.y())-pt0.y();
      double len=std::hypot(dx,dy); if(!len)return getPointObstruction(pt0,dist);
      const double ux=dx/len,uy=dy/len; const double r=dist*1.000001+2;
      auto p=[](double x,double y){return odb::Point(std::lround(x),std::lround(y));};
      return std::vector<odb::Point>{p(pt0.x()-ux*r-uy*r,pt0.y()-uy*r+ux*r),
        p(pt1.x()+ux*r-uy*r,pt1.y()+uy*r+ux*r),p(pt1.x()+ux*r+uy*r,pt1.y()+uy*r-ux*r),
        p(pt0.x()-ux*r+uy*r,pt0.y()-uy*r-ux*r),p(pt0.x()-ux*r-uy*r,pt0.y()-uy*r+ux*r)};
    }''')
    router = strip_includes((ROOT/'upstream/RDLRouter.cpp').read_text(encoding='utf-8'))
    # Remove GUI-only polygon pin inspection (requires the real database).
    a = router.index('  // Check for intersections with non-rect edges')
    b = router.index('  target.grid_access = std::move(snap_pts);', a)
    router = router[:a]+router[b:]
    # No database writer, no OpenDB inst/master shapes or access vias.
    for signature in ('void RDLRouter::writeToDb(', 'std::set<odb::Polygon> RDLRouter::getITermShapes(',
                      'void RDLRouter::populateObstructions(', 'odb::dbTechLayer* RDLRouter::getOtherLayer('):
        router = body(router, signature, '{ return {}; }' if not signature.startswith('void') else '{}')
    a = router.index('odb::Rect RDLRouter::correctEndPoint(')
    b = router.index('void RDLRouter::writeToDb(', a)
    router = router[:a]+router[b:]
    router = body(router, 'bool RDLRouter::isCoverTerm(', '{ return true; }')
    router = body(router, 'RDLRouter::generateRoutingTargets(', '''{
      odb::PtrMap<odb::dbITerm,std::vector<RouteTarget>> targets;
      for(auto* t:net->terms)targets[t].push_back({t->point,t->getBBox(),t,layer_,{}});
      return targets;
    }''')
    # Failure means a disconnected component, even if every terminal has one wire.
    router = body(router, 'std::vector<RDLSegment*> RDLRouter::getFailedRoutes()', '''{
      std::vector<RDLSegment*> failed;
      for(auto& net:routes_)for(auto& s:net->getSegments())if(!s->isRouted())failed.push_back(s.get());
      return failed;
    }''')
    router = router.replace('if (last_itr_routed == routed_terms)', 'if (false /* covered terminals do not prove connectivity */)')
    # The remaining route() is the original scheduling and local ripup loop.
    a = router.index('  const int failed_net_count = reportFailedRoutes();')
    b = router.index('\nvoid RDLRouter::removeTerminalAccess', a)
    router = router[:a]+'  reportFailedRoutes();\n}\n'+router[b:]
    router = router.replace('while (!route_queue.empty()) {', 'while (!route_queue.empty()) {\n    standalone::checkpoint();')
    router = router.replace('odb::dbNet* net = src->getNet();', '''odb::dbNet* net = src->getNet();
    active_net_ = net;
    const auto attempt_expanded=standalone::expanded;
    const auto attempt_started=standalone::seconds();''')
    router = router.replace('    if (dst != nullptr) {', '''    standalone::emit({{"event","route_started"},{"net",net->name},{"source",src->id},
      {"target",dst?dst->id:-1},{"priority",segment->getPriority()}});
    if (dst != nullptr) {''', 1)
    router = router.replace('    if (!segment->isRouted()) {\n      if (segment->hasNextTerminal())', '''    standalone::emit({{"event","route_result"},{"net",net->name},{"source",src->id},
      {"target",dst?dst->id:-1},{"routed",segment->isRouted()},{"priority",segment->getPriority()},
      {"points",segment->getRoutePoints().size()},{"expanded",standalone::expanded},
      {"attempt_expanded",standalone::expanded-attempt_expanded},
      {"attempt_seconds",standalone::seconds()-attempt_started}});
    standalone::snapshot();
    if (!segment->isRouted()) {\n      if (segment->hasNextTerminal())''')
    router = router.replace('      // ripup routing', '      standalone::emit({{"event","ripup"},{"iteration",iteration_count},{"removed",ripup.size()},{"failed",failed.size()}});\n      // ripup routing')
    # Original grid filter assumed positive database coordinates.
    router = router.replace('const int start = width_ / 2 + 1;', 'const int start = std::numeric_limits<int>::min();')
    # Occupancy is net-dependent: never remove base edges for a terminal that
    # may belong to the current net (including nested same-net circles).
    router = router.replace('return addGraphEdge(point0, point1, {});',
                            'return addGraphEdge(point0, point1, {.check_obstructions=false});')
    router = router.replace('    if (u == goal_) {', '    standalone::visit();\n    if (u == goal_) {')
    router = router.replace('  const int num_vertices = boost::num_vertices(graph_);', '  standalone::search_expanded=0;\n  const int num_vertices = boost::num_vertices(graph_);')
    router = router.replace('  } catch (const RDLRouterGoalFound&)', '  } catch (const standalone::SearchLimit&) {\n    standalone::emit({{"event","search_limit"}}); return {};\n  } catch (const RDLRouterGoalFound&)')
    # Replace adapters and geometry-sensitive operations with reviewed functions.
    adapters = (ROOT/'adapters.cpp').read_text(encoding='utf-8')
    for match in re.finditer(r'// REPLACE: (.+)\n', adapters):
        signature = match.group(1)
        begin = match.end()
        end = adapters.find('// REPLACE:', begin)
        replacement = adapters[begin:end if end >= 0 else len(adapters)].strip()
        router = body(router, signature, replacement)
    # Preserve upstream A* implementation; replace physical edge removal by an
    # exact, net-aware occupancy filter. This avoids unsafe edge restoration.
    router = router.replace('  standalone::search_expanded=0;', '''  wires_.clear();wire_tree_.clear();
  for(auto& n:routes_)for(auto& s:n->getSegments())if(s->isRouted() && n->getNet()!=active_net_){
    const auto& pts=s->getRoutePoints();
    for(size_t i=1;i<pts.size();++i){
      wire_tree_.insert({odb::Rect(pts[i-1],pts[i]),wires_.size()});
      wires_.push_back({pts[i-1],pts[i],n->getNet()});
    }
  }
  std::function<bool(GridGraphEdge)> legal=[this](GridGraphEdge e){return !isEdgeObstructed(vertex_point_map_.at(e.m_source),vertex_point_map_.at(e.m_target),true);};
  boost::filtered_graph<GridGraph,decltype(legal)> available(graph_,legal);
  standalone::search_expanded=0;''')
    router = router.replace('        graph_,\n        start,', '        available,\n        start,')
    (out/'engine.cpp').write_text('#include "../compat.h"\n#include "RDLRouter.h"\n#include "RDLSegment.h"\n#include "RDLNet.h"\n'+net+segment+router, encoding='utf-8')


if __name__ == '__main__':
    generate()
