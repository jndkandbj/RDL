#include "../compat.h"
#include "RDLRouter.h"
#include "RDLSegment.h"
#include "RDLNet.h"
// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026, The OpenROAD Authors


#include <algorithm>
#include <array>
#include <map>
#include <memory>
#include <set>
#include <unordered_map>
#include <utility>
#include <vector>



#include "boost/geometry/geometry.hpp"
#include "boost/polygon/polygon.hpp"




namespace pad {

RDLNet::RDLNet(odb::dbNet* net) : net_(net)
{
}

bool RDLNet::isRouted() const
{
  for (const auto& segment : segments_) {
    if (!segment->isRouted()) {
      return false;
    }
  }
  return true;
}

bool RDLNet::isFailed() const
{
  for (const auto& segment : segments_) {
    if (segment->isFailed()) {
      return true;
    }
  }
  return false;
}

void RDLNet::addSegment(odb::dbITerm* iterm,
                        const std::vector<odb::dbITerm*>& terminals)
{
  segments_.emplace_back(std::make_unique<RDLSegment>(this, iterm, terminals));
}

void RDLNet::finalizeSegments()
{
  bool has_non_cover = false;
  for (const auto& segment : segments_) {
    for (odb::dbITerm* dest : segment->getTerminals()) {
      if (!RDLRouter::isCoverTerm(dest)) {
        has_non_cover = true;
        break;
      }
    }
    if (has_non_cover) {
      break;
    }
  }

  if (!has_non_cover && !segments_.empty()) {
    // Remove one cover segment only route N-1 segments
    // Overwise we route the same cover more than once.
    segments_.pop_back();
  }
}

void RDLNet::updateRoute(RDLSegment* segment)
{
  if (segment->isRouted()) {
    odb::dbITerm* source = segment->getTerminal();
    if (!RDLRouter::isCoverTerm(source)) {
      routed_noncover_terminals_.insert(source);
    }
    for (odb::dbITerm* dest : segment->getRoutedTerminals()) {
      routed_pairs_[source].insert(dest);
      routed_pairs_[dest].insert(source);
      if (!RDLRouter::isCoverTerm(dest)) {
        routed_noncover_terminals_.insert(dest);
      }
    }
  } else if (!routed_pairs_.empty() || !routed_noncover_terminals_.empty()) {
    odb::dbITerm* source = segment->getTerminal();
    if (!RDLRouter::isCoverTerm(source)) {
      routed_noncover_terminals_.erase(source);
    }
    for (odb::dbITerm* dest : segment->getRoutedTerminals()) {
      routed_pairs_[source].erase(dest);
      routed_pairs_[dest].erase(source);
      if (!RDLRouter::isCoverTerm(dest)) {
        routed_noncover_terminals_.erase(dest);
      }
    }
  }
}

bool RDLNet::isRouted(odb::dbITerm* source, odb::dbITerm* dest) const
{
  if (source == dest) {
    return true;
  }

  odb::PtrSet<odb::dbITerm> visited;
  return isRouted(source, dest, visited);
}

bool RDLNet::isRouted(odb::dbITerm* source,
                      odb::dbITerm* dest,
                      odb::PtrSet<odb::dbITerm>& visited) const
{
  auto find_source = routed_pairs_.find(source);
  if (find_source == routed_pairs_.end()) {
    return false;
  }

  const auto& dests = find_source->second;
  if (dests.find(dest) != dests.end()) {
    return true;
  }

  // Decend the routes to check
  for (odb::dbITerm* routed_dest : dests) {
    if (visited.find(routed_dest) == visited.end()) {
      visited.insert(routed_dest);
      if (isRouted(routed_dest, dest, visited)) {
        return true;
      }
    }
  }

  return false;
}

bool RDLNet::isNonCoverRouted(odb::dbITerm* iterm) const
{
  return routed_noncover_terminals_.find(iterm)
         != routed_noncover_terminals_.end();
}

}  // namespace pad
// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2024-2026, The OpenROAD Authors


#include <algorithm>
#include <map>
#include <memory>
#include <set>
#include <unordered_map>
#include <utility>
#include <vector>



#include "boost/geometry/geometry.hpp"
#include "boost/polygon/polygon.hpp"




namespace pad {

RDLSegment::RDLSegment(RDLNet* net,
                       odb::dbITerm* source,
                       const std::vector<odb::dbITerm*>& dests)
    : net_(net),
      iterm_(source),
      priority_(0),
      route_pending_(false),
      locked_(false),
      routed_(false),
      terminals_(dests)
{
  std::erase_if(terminals_, [this](odb::dbITerm* other) {
    return iterm_->getInst() == other->getInst();
  });

  const odb::Point iterm_center = iterm_->getBBox().center();
  std::ranges::stable_sort(
      terminals_, [&iterm_center](odb::dbITerm* lhs, odb::dbITerm* rhs) {
        const bool lhs_cover = RDLRouter::isCoverTerm(lhs);
        const bool rhs_cover = RDLRouter::isCoverTerm(rhs);

        const auto lhs_dist = odb::Point::squaredDistance(
            iterm_center, lhs->getBBox().center());
        const auto rhs_dist = odb::Point::squaredDistance(
            iterm_center, rhs->getBBox().center());
        // sort non-cover terms first
        if (lhs_cover != rhs_cover) {
          return lhs_cover < rhs_cover;
        }
        if (lhs_dist != rhs_dist) {
          return lhs_dist < rhs_dist;
        }
        return lhs->getId() < rhs->getId();
      });

  resetRoute();
}

odb::dbNet* RDLSegment::getNet() const
{
  return net_->getNet();
}

odb::dbITerm* RDLSegment::peakNextTerminal() const
{
  return *next_;
}

odb::dbITerm* RDLSegment::getNextTerminal()
{
  odb::dbITerm* iterm = peakNextTerminal();

  next_++;

  return iterm;
}

odb::dbITerm* RDLSegment::getNextDestinationTerminal()
{
  if (!hasNextTerminal()) {
    return nullptr;
  }

  odb::dbITerm* dst = nullptr;
  do {
    if (!hasNextTerminal()) {
      return nullptr;
    }
    dst = getNextTerminal();
  } while (net_->isNonCoverRouted(dst) || net_->isRouted(iterm_, dst));
  return dst;
}

bool RDLSegment::compare(const RDLSegment* other) const
{
  const auto lhs_priority = -getPriority();
  const auto rhs_priority = -other->getPriority();
  if (!hasNextTerminal() || !other->hasNextTerminal()
      || lhs_priority != rhs_priority) {
    return lhs_priority > rhs_priority;
  }
  const auto lhs_order = getNet()->route_order;
  const auto rhs_order = other->getNet()->route_order;
  if (lhs_order != rhs_order) {
    return lhs_order > rhs_order;
  }

  const auto& lhs_shortest = peakNextTerminal();
  const auto lhs_dist = odb::Point::squaredDistance(
      getTerminal()->getBBox().center(), lhs_shortest->getBBox().center());

  const auto& rhs_shortest = other->peakNextTerminal();
  const auto rhs_dist
      = odb::Point::squaredDistance(other->getTerminal()->getBBox().center(),
                                    rhs_shortest->getBBox().center());

  if (lhs_dist == rhs_dist) {
    return getTerminal()->getId() < other->getTerminal()->getId();
  }

  return lhs_dist > rhs_dist;
}

void RDLSegment::setRoute(
    const std::unordered_map<GridGraphVertex, odb::Point>& vertex_point_map,
    const std::vector<GridGraphVertex>& vertex,
    const std::vector<RDLRouter::GridEdge>& removed_edges,
    const RouteTarget* source,
    const RouteTarget* target,
    const RDLRouter::TerminalAccess& access_source,
    const RDLRouter::TerminalAccess& access_dest)
{
  route_vertex_ = vertex;
  for (const auto& vertex : route_vertex_) {
    route_pts_.push_back(vertex_point_map.at(vertex));
  }
  route_edges_ = removed_edges;
  route_source_ = source;
  route_dest_ = target;
  access_source_ = access_source;
  access_dest_ = access_dest;

  // Forward removed edges from access
  for (const auto& edge : access_source_.removed_edges) {
    if (contains(edge.source) || contains(edge.target)) {
      route_edges_.push_back(edge);
    }
  }
  for (const auto& edge : access_dest_.removed_edges) {
    if (contains(edge.source) || contains(edge.target)) {
      route_edges_.push_back(edge);
    }
  }

  setRouted();
  net_->updateRoute(this);
}

void RDLSegment::resetRoute()
{
  if (locked_) {
    return;
  }

  routed_ = false;
  net_->updateRoute(this);

  route_vertex_.clear();
  route_pts_.clear();
  route_edges_.clear();
  route_source_ = nullptr;
  route_dest_ = nullptr;
  route_pending_ = true;
  access_source_ = {};
  access_dest_ = {};

  next_ = terminals_.begin();
}

bool RDLSegment::isIntersecting(RDLSegment* other, int extent) const
{
  // check current next_
  // if at end of next, select begin + priority offset (modulo)
  // this ensures the ripup does something different (by checking
  // different destinations, where possible) if a route fails to
  // route more than one time.
  const int dst_idx = priority_ % terminals_.size();
  odb::dbITerm* dst = terminals_[dst_idx];

  // create line with width (extent * (priority + 1))
  const odb::Point pt0 = iterm_->getBBox().center();
  const odb::Point pt1 = dst->getBBox().center();
  const std::vector<odb::Point> line_segment = {pt0, pt1};

  const int margin = (priority_ + 1) * extent;

  // check intersection with routed other
  for (const auto& pt : other->getRoutePoints()) {
    if (boost::geometry::intersects(
            line_segment, RDLSegment::getPointObstruction(pt, margin))) {
      return true;
    }
  }

  return false;
}

bool RDLSegment::isIntersecting(const odb::Line& line, int extent) const
{
  if (!isRouted()) {
    return false;
  }

  const std::vector<odb::Point> line_segment = line.getPoints();

  for (const auto& pt : route_pts_) {
    if (boost::geometry::intersects(
            line_segment, RDLSegment::getPointObstruction(pt, extent))) {
      return true;
    }
  }

  return false;
}

bool RDLSegment::isIntersecting(const odb::Point& point,
                                int width,
                                int spacing) const
{
  if (!isRouted()) {
    return false;
  }

  const int sq_extect = (width + spacing) / 2;
  const odb::Rect point_rect
      = RDLSegment::getPointObstruction(point, sq_extect);

  if (!getBBox(sq_extect).intersects(point_rect)) {
    return false;
  }

  std::vector<std::pair<odb::Point, odb::Point>> edges45;
  for (int i = 0; i < route_pts_.size(); i++) {
    const auto& pt = route_pts_[i];
    if (point_rect.intersects(RDLSegment::getPointObstruction(pt, sq_extect))) {
      return true;
    }

    if (i > 0) {
      const auto& prev_pt = route_pts_[i - 1];
      if (RDLSegment::is45DegreeEdge(prev_pt, pt)) {
        edges45.emplace_back(prev_pt, pt);
      }
    }
  }

  if (edges45.empty()) {
    return false;
  }

  const int oct_extent = width / 2 + spacing + 1;
  for (const auto& [prev_pt, pt] : edges45) {
    if (boost::geometry::covered_by(
            point, RDLSegment::getEdgeObstruction(prev_pt, pt, oct_extent))) {
      return true;
    }
  }

  return false;
}

odb::Rect RDLSegment::getPointObstruction(const odb::Point& pt, int dist)
{
  return odb::Rect(pt.x() - dist, pt.y() - dist, pt.x() + dist, pt.y() + dist);
}

odb::Polygon RDLSegment::getEdgeObstruction(const odb::Point& pt0,
                                            const odb::Point& pt1,
                                            int dist)
{
      // Conservative capsule envelope; exact distances are used for legality.
      const double dx=double(pt1.x())-pt0.x(),dy=double(pt1.y())-pt0.y();
      double len=std::hypot(dx,dy); if(!len)return getPointObstruction(pt0,dist);
      const double ux=dx/len,uy=dy/len; const double r=dist*1.000001+2;
      auto p=[](double x,double y){return odb::Point(std::lround(x),std::lround(y));};
      return std::vector<odb::Point>{p(pt0.x()-ux*r-uy*r,pt0.y()-uy*r+ux*r),
        p(pt1.x()+ux*r-uy*r,pt1.y()+uy*r+ux*r),p(pt1.x()+ux*r+uy*r,pt1.y()+uy*r-ux*r),
        p(pt0.x()-ux*r+uy*r,pt0.y()-uy*r-ux*r),p(pt0.x()-ux*r-uy*r,pt0.y()-uy*r+ux*r)};
    }

bool RDLSegment::is45DegreeEdge(const odb::Point& pt0, const odb::Point& pt1)
{
  return pt0.x() != pt1.x() && pt0.y() != pt1.y();
}

bool RDLSegment::contains(const odb::Point& pt) const
{
  return std::ranges::find(route_pts_, pt) != route_pts_.end();
}

void RDLSegment::preprocess(odb::dbTechLayer* layer, utl::Logger* logger)
{ /* Circle connectivity is established by explicit routes. */ }

odb::PtrSet<odb::dbITerm> RDLSegment::getRoutedTerminals() const
{
  if (!routed_terminals_.empty()) {
    return routed_terminals_;
  }

  odb::PtrSet<odb::dbITerm> terms;
  if (route_source_) {
    terms.insert(route_source_->terminal);
  }
  if (route_dest_) {
    terms.insert(route_dest_->terminal);
  }

  return terms;
}

void RDLSegment::setRouted()
{
  routed_ = true;

  // Compute BBox
  bbox_.mergeInit();

  for (odb::dbITerm* iterm : getRoutedTerminals()) {
    bbox_.merge(iterm->getBBox());
  }
  for (const odb::Point& pt : route_pts_) {
    bbox_.merge(pt);
  }
  for (const odb::Rect& stub : stubs_) {
    bbox_.merge(stub);
  }
}

odb::Rect RDLSegment::getBBox(int bloat) const
{
  if (bloat == 0) {
    return bbox_;
  }
  odb::Rect bloated_bbox;
  bbox_.bloat(bloat, bloated_bbox);
  return bloated_bbox;
}

void RDLSegment::reportRoutePairs(utl::Logger* logger) const
{
  std::string pairs;
  for (const auto& iterm : terminals_) {
    if (!pairs.empty()) {
      pairs += ", ";
    }
    pairs += iterm->getName();
  }
  logger->report("Route {} -> {}", iterm_->getName(), pairs);
}

std::vector<odb::dbITerm*> RDLSegment::getUnroutedTerminals() const
{
  std::vector<odb::dbITerm*> unrouted;
  for (const auto& iterm : terminals_) {
    if (!net_->isRouted(iterm_, iterm)) {
      unrouted.push_back(iterm);
    }
  }
  return unrouted;
}

}  // namespace pad
// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2023-2025, The OpenROAD Authors


#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <list>
#include <map>
#include <memory>
#include <queue>
#include <set>
#include <string>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>





#include "boost/geometry/geometry.hpp"
#include "boost/graph/astar_search.hpp"
#include "boost/graph/lookup_edge.hpp"
#include "boost/polygon/polygon.hpp"









namespace pad {

namespace {

// Order routes by their source terminal id so ripup iteration (and the edge
// re-add order it drives) is deterministic, not heap-address dependent.
struct RDLSegmentPtrLess
{
  bool operator()(const RDLSegment* lhs, const RDLSegment* rhs) const
  {
    return lhs->getTerminal()->getId() < rhs->getTerminal()->getId();
  }
};

bool compareRouteTargets(const RouteTarget& lhs, const RouteTarget& rhs)
{
  if (lhs.center.x() != rhs.center.x()) {
    return lhs.center.x() < rhs.center.x();
  }
  if (lhs.center.y() != rhs.center.y()) {
    return lhs.center.y() < rhs.center.y();
  }
  if (lhs.shape.xMin() != rhs.shape.xMin()) {
    return lhs.shape.xMin() < rhs.shape.xMin();
  }
  if (lhs.shape.yMin() != rhs.shape.yMin()) {
    return lhs.shape.yMin() < rhs.shape.yMin();
  }
  if (lhs.shape.xMax() != rhs.shape.xMax()) {
    return lhs.shape.xMax() < rhs.shape.xMax();
  }
  if (lhs.shape.yMax() != rhs.shape.yMax()) {
    return lhs.shape.yMax() < rhs.shape.yMax();
  }
  return lhs.terminal->getId() < rhs.terminal->getId();
}

}  // namespace

class RDLRouterDistanceHeuristic
    : public boost::astar_heuristic<GridGraph, int64_t>
{
 public:
  RDLRouterDistanceHeuristic(
      const std::unordered_map<GridGraphVertex, odb::Point>& vertex_map,
      const std::vector<GridGraphVertex>& predecessor,
      const GridGraphVertex& start_vertex,
      const odb::Point& goal,
      float turn_penalty)
      : vertex_map_(vertex_map),
        predecessor_(predecessor),
        start_vertex_(start_vertex),
        goal_(goal),
        turn_penalty_(turn_penalty)
  {
  }
  int64_t operator()(GridGraphVertex vt_next)
  {
    const auto& pt_next = vertex_map_.at(vt_next);

    const int64_t distance = RDLRouter::distance(goal_, pt_next);

    const auto& vt_curr = predecessor_[vt_next];
    if (start_vertex_ == vt_curr) {
      return distance;
    }

    const auto& vt_prev = predecessor_[vt_curr];
    if (start_vertex_ == vt_prev) {
      return distance;
    }

    const auto& pt_curr = vertex_map_.at(vt_curr);
    const auto& pt_prev = vertex_map_.at(vt_prev);

    const odb::Point incoming_vec(pt_curr.x() - pt_prev.x(),
                                  pt_curr.y() - pt_prev.y());
    const odb::Point outgoing_vec(pt_next.x() - pt_curr.x(),
                                  pt_next.y() - pt_curr.y());

    int64_t penalty = 0;
    if (incoming_vec != outgoing_vec) {
      penalty = turn_penalty_ * RDLRouter::distance(pt_prev, pt_curr);
    }

    return distance + penalty;
  }

 private:
  const std::unordered_map<GridGraphVertex, odb::Point>& vertex_map_;
  const std::vector<GridGraphVertex>& predecessor_;
  const GridGraphVertex& start_vertex_;
  odb::Point goal_;
  const float turn_penalty_;
};

struct RDLRouterGoalFound
{
};  // exception for termination

// visitor that terminates when we find the goal
template <class Vertex>
class RDLRouterGoalVisitor : public boost::default_astar_visitor
{
 public:
  explicit RDLRouterGoalVisitor(GridGraphVertex goal) : goal_(goal) {}
  template <class Graph>
  void examine_vertex(Vertex u, Graph& g)
  {
    standalone::visit();
    if (u == goal_) {
      throw RDLRouterGoalFound();
    }
  }

 private:
  GridGraphVertex goal_;
};

//////////////////////////////////////////////////////////////

RDLRouter::RDLRouter(
    utl::Logger* logger,
    odb::dbBlock* block,
    odb::dbTechLayer* layer,
    odb::dbTechVia* bump_via,
    odb::dbTechVia* pad_via,
    const odb::PtrMap<odb::dbITerm, odb::dbITerm*>& routing_map,
    int width,
    int spacing,
    bool allow45,
    bool fixed,
    float turn_penalty,
    int max_iterations)
    : logger_(logger),
      block_(block),
      layer_(layer),
      bump_accessvia_(bump_via),
      pad_accessvia_(pad_via),
      width_(width),
      spacing_(spacing),
      allow45_(allow45),
      fixed_(fixed),
      turn_penalty_(turn_penalty),
      max_router_iterations_(max_iterations),
      routing_map_(routing_map),
      gui_(nullptr)
{
  if (width_ == 0) {
    width_ = layer_->getWidth();
  }
  if (width_ < layer_->getWidth()) {
    const double dbus = block_->getDbUnitsPerMicron();
    logger_->warn(
        utl::PAD,
        3,
        "{:.3f}um is below the minimum width for {}, changing to {:.3f}um",
        width_ / dbus,
        layer_->getName(),
        layer_->getWidth() / dbus);
    width_ = layer_->getWidth();
  }
  if (spacing_ == 0) {
    spacing_ = layer_->getSpacing(width_);
  }
  if (spacing_ < layer_->getSpacing(width_)) {
    const double dbus = block_->getDbUnitsPerMicron();
    logger_->warn(
        utl::PAD,
        4,
        "{:.3f}um is below the minimum spacing for {}, changing to {:.3f}um",
        spacing_ / dbus,
        layer_->getName(),
        layer_->getSpacing(width_) / dbus);
    spacing_ = layer_->getSpacing(width_);
  }
}

RDLRouter::~RDLRouter()
{
  if (gui_ != nullptr) {
    gui_->setRouter(nullptr);
  }
}

void RDLRouter::buildIntialRouteSet()
{
  routes_.clear();

  for (const auto& [net, iterm_targets] : routing_targets_) {
    auto rdlroute = std::make_shared<RDLNet>(net);
    routes_.push_back(rdlroute);
    for (const auto& [iterm, targets] : iterm_targets) {
      if (!isCoverTerm(iterm)) {
        // only collect cover terms
        continue;
      }

      std::vector<odb::dbITerm*> iterm_pairs;
      auto assigned_route = routing_map_.find(iterm);
      if (assigned_route != routing_map_.end()) {
        if (assigned_route->second != nullptr) {
          iterm_pairs.push_back(assigned_route->second);
        }
      } else {
        for (const auto& [piterm, targets] : iterm_targets) {
          if (iterm->getInst() != piterm->getInst()) {
            iterm_pairs.push_back(piterm);
          }
        }
      }

      if (iterm_pairs.empty()) {
        continue;
      }

      rdlroute->addSegment(iterm, iterm_pairs);
    }
    rdlroute->finalizeSegments();
  }

  if (logger_->debugCheck(utl::PAD, "RouterPairs", 1)) {
    for (const auto& route : routes_) {
      for (const auto& segment : route->getSegments()) {
        segment->reportRoutePairs(logger_);
      }
    }
  }
}

int RDLRouter::getRoutingTermCount() const
{
  odb::PtrSet<odb::dbITerm> terms;
  for (const auto& route : routes_) {
    for (const auto& segment : route->getSegments()) {
      if (segment->isRouted()) {
        const auto& routed_terminals = segment->getRoutedTerminals();
        terms.insert(routed_terminals.begin(), routed_terminals.end());
      } else {
        terms.insert(segment->getTerminal());
        const auto& terminals = segment->getTerminals();
        terms.insert(terminals.begin(), terminals.end());
      }
    }
  }
  return terms.size();
}

odb::PtrSet<odb::dbITerm> RDLRouter::getRoutedTerms() const
{
  odb::PtrSet<odb::dbITerm> terms;
  for (const auto& route : routes_) {
    for (const auto& segment : route->getSegments()) {
      if (segment->isRouted()) {
        const auto& routed_terminals = segment->getRoutedTerminals();
        terms.insert(routed_terminals.begin(), routed_terminals.end());
      }
    }
  }
  return terms;
}

std::vector<RDLSegment*> RDLRouter::getFailedRoutes() const
{
      std::vector<RDLSegment*> failed;
      for(auto& net:routes_)for(auto& s:net->getSegments())if(!s->isRouted())failed.push_back(s.get());
      return failed;
    }

int RDLRouter::reportFailedRoutes() const
{
  odb::PtrMap<odb::dbNet, odb::PtrSet<odb::dbITerm>> failed;
  odb::PtrMap<odb::dbITerm, RDLSegment*> route_map;
  for (auto* segment : getFailedRoutes()) {
    route_map[segment->getTerminal()] = segment;
    failed[segment->getNet()].insert(segment->getTerminal());
  }

  if (!failed.empty()) {
    logger_->warn(
        utl::PAD, 6, "Failed to route the following {} nets:", failed.size());
    for (const auto& [net, iterms] : failed) {
      logger_->report("  {}", net->getName());
      for (auto* iterm : iterms) {
        const auto no_routes_to = route_map[iterm]->getUnroutedTerminals();

        const size_t max_print_length = 5;
        std::string terms;
        for (size_t i = 0; i < no_routes_to.size() && i < max_print_length;
             i++) {
          if (!terms.empty()) {
            terms += ", ";
          }
          terms += no_routes_to[i]->getName();
        }
        if (no_routes_to.size() < max_print_length) {
          logger_->report("    {} -> {}", iterm->getName(), terms);
        } else {
          logger_->report("    {} -> {}, ... ({} possible terminals)",
                          iterm->getName(),
                          terms,
                          no_routes_to.size());
        }
      }
    }
  }

  return failed.size();
}

void RDLRouter::route(const std::vector<odb::dbNet*>& nets)
{
  if (debug_net_ != nullptr) {
    logger_->report("RDL Router debugging net: {}", debug_net_->getName());
  }
  routing_targets_.clear();

  // Build list of routing targets
  for (auto* net : nets) {
    const auto targets = generateRoutingTargets(net);
    if (targets.size() > 1) {
      routing_targets_[net] = targets;
    }
  }

  if (routing_targets_.empty()) {
    logger_->error(utl::PAD, 43, "Nothing to route");
  }

  const double dbus = block_->getDbUnitsPerMicron();

  // Build obstructions
  populateObstructions(nets);

  // build graph
  makeGraph();

  // Determine access points
  std::unordered_map<odb::Point, GridGraphEdgeSet> remove_edges;
  for (auto& [net, iterm_targets] : routing_targets_) {
    for (auto& [iterm, targets] : iterm_targets) {
      for (auto& target : targets) {
        populateTerminalAccessPoints(target, remove_edges);
      }
      cleanupTerminalAccessPoints(iterm, targets);
    }
  }
  // Remove edges that would cause a violation with terminal access
  cleanupGraphEdges(remove_edges);
  remove_edges.clear();

  if (gui_ != nullptr) {
    gui_->pause("routing graph and terminal access points are built", false);
  }

  // Build list of routes
  buildIntialRouteSet();

  // Process preprocessing
  for (const auto& route : routes_) {
    for (const auto& segment : route->getSegments()) {
      segment->preprocess(layer_, logger_);
    }
  }

  // create priority queue
  auto route_compare
      = [](RDLSegment* lhs, RDLSegment* rhs) { return lhs->compare(rhs); };
  std::priority_queue<RDLSegment*,
                      std::vector<RDLSegment*>,
                      decltype(route_compare)>
      route_queue;

  logger_->info(utl::PAD, 5, "Routing {} nets", nets.size());

  // track iteration information
  int iteration_count = 0;
  odb::PtrSet<odb::dbITerm> last_itr_routed;

  // add initial queue
  for (const auto& route : routes_) {
    for (const auto& segment : route->getSegments()) {
      if (!segment->isRouted()) {
        // Only add routes that need to routed
        route_queue.push(segment.get());
      }
    }
  }

  while (!route_queue.empty()) {
    standalone::checkpoint();
    RDLSegment* segment = route_queue.top();
    odb::dbITerm* src = segment->getTerminal();
    route_queue.pop();

    segment->markRouting();

    odb::dbNet* net = src->getNet();
    active_net_ = net;
    const auto attempt_expanded=standalone::expanded;
    const auto attempt_started=standalone::seconds();

    auto& net_targets = routing_targets_[net];

    // get the next destination
    odb::dbITerm* dst = segment->getNextDestinationTerminal();
    standalone::emit({{"event","route_started"},{"net",net->name},{"source",src->id},
      {"target",dst?dst->id:-1},{"priority",segment->getPriority()}});
    if (dst != nullptr) {
      // create ordered set of iterm targets
      std::vector<TargetPair> targets;
      for (const auto& src_target : net_targets[src]) {
        for (const auto& dst_target : net_targets[dst]) {
          targets.push_back(TargetPair{&src_target, &dst_target});
        }
      }

      std::ranges::stable_sort(targets, [](const auto& lhs, const auto& rhs) {
        const auto lhs_dist = distance(lhs);
        const auto rhs_dist = distance(rhs);
        if (lhs_dist != rhs_dist) {
          return lhs_dist < rhs_dist;
        }
        if (lhs.target0->center.x() != rhs.target0->center.x()) {
          return lhs.target0->center.x() < rhs.target0->center.x();
        }
        if (lhs.target0->center.y() != rhs.target0->center.y()) {
          return lhs.target0->center.y() < rhs.target0->center.y();
        }
        if (lhs.target1->center.x() != rhs.target1->center.x()) {
          return lhs.target1->center.x() < rhs.target1->center.x();
        }
        return lhs.target1->center.y() < rhs.target1->center.y();
      });

      debugPrint(
          logger_,
          utl::PAD,
          "Router",
          2,
          "Routing {} -> {} ({}): ({:.3f}um) / {} target pairs / {} priority",
          src->getName(),
          dst->getName(),
          net->getName(),
          distance(src->getBBox().center(), dst->getBBox().center()) / dbus,
          targets.size(),
          segment->getPriority());

      for (auto& points : targets) {
        debugPrint(logger_,
                   utl::PAD,
                   "Router",
                   3,
                   "Routing {} ({:.3f}um, {:.3f}um) -> ({:.3f}um, {:.3f}um) : "
                   "({:.3f}um)",
                   net->getName(),
                   points.target0->center.x() / dbus,
                   points.target0->center.y() / dbus,
                   points.target1->center.x() / dbus,
                   points.target1->center.y() / dbus,
                   distance(points) / dbus);

        const TerminalAccess access0
            = insertTerminalAccess(*points.target0, *points.target1);
        const TerminalAccess access1
            = insertTerminalAccess(*points.target1, *points.target0);

        auto route_vextex = run(points.target0->center, points.target1->center);

        if (!route_vextex.empty()) {
          debugPrint(logger_,
                     utl::PAD,
                     "Router",
                     3,
                     "Route segments {}",
                     route_vextex.size());
          const auto route_edges = commitRoute(route_vextex);
          segment->setRoute(vertex_point_map_,
                            route_vextex,
                            route_edges,
                            points.target0,
                            points.target1,
                            access0,
                            access1);
        }

        removeTerminalAccess(access0);
        removeTerminalAccess(access1);

        if (segment->isRouted()) {
          break;
        }
      }
    }

    standalone::emit({{"event","route_result"},{"net",net->name},{"source",src->id},
      {"target",dst?dst->id:-1},{"routed",segment->isRouted()},{"priority",segment->getPriority()},
      {"points",segment->getRoutePoints().size()},{"expanded",standalone::expanded},
      {"attempt_expanded",standalone::expanded-attempt_expanded},
      {"attempt_seconds",standalone::seconds()-attempt_started}});
    standalone::snapshot();
    if (!segment->isRouted()) {
      if (segment->hasNextTerminal()) {
        route_queue.push(segment);
      }
    }

    if (gui_ != nullptr
        && (logger_->debugCheck(utl::PAD, "Router", 3) || isDebugNet(net))) {
      const bool use_timeout = segment->isRouted() && !isDebugNet(net);
      gui_->pause(
          fmt::format("{} {} on {} ({} route(s) left in the queue)",
                      segment->isRouted() ? "routed" : "failed to route",
                      src->getName(),
                      net->getName(),
                      route_queue.size()),
          use_timeout);
    }

    if (route_queue.empty() && iteration_count < max_router_iterations_) {
      // at the end of the queue, should check for failures and retry
      iteration_count++;

      const auto routed_terms = getRoutedTerms();
      logger_->info(utl::PAD,
                    37,
                    "End of routing iteration {}: {:.1f}% complete",
                    iteration_count,
                    100 * static_cast<double>(routed_terms.size())
                        / getRoutingTermCount());

      if (false /* covered terminals do not prove connectivity */) {
        continue;
      }
      last_itr_routed = routed_terms;

      std::vector<RDLSegment*> failed = getFailedRoutes();

      if (failed.empty()) {
        continue;
      }

      if (gui_ != nullptr
          && (logger_->debugCheck(utl::PAD, "Router", 2) || isDebugNet(net))) {
        gui_->pause(fmt::format("{} route(s) failed at the end of routing "
                                "iteration {}, before ripup",
                                failed.size(),
                                iteration_count),
                    false);
      }

      debugPrint(logger_,
                 utl::PAD,
                 "Router_ripup",
                 1,
                 "Failed routes at end of {} iteration: {} routes",
                 iteration_count,
                 failed.size());

      for (const auto& route : failed) {
        debugPrint(logger_,
                   utl::PAD,
                   "Router_ripup",
                   2,
                   "  {}",
                   route->getTerminal()->getName());
      }

      // find routes to ripup
      std::set<RDLSegment*, RDLSegmentPtrLess> ripup;
      for (const auto& failed_route : failed) {
        for (const auto& route : routes_) {
          for (const auto& segment : route->getSegments()) {
            if (!segment->isRouted()) {
              continue;
            }
            if (!segment->allowRipup(failed_route->getPriority())) {
              continue;
            }
            if (failed_route->isIntersecting(segment.get(),
                                             spacing_ + width_)) {
              ripup.insert(segment.get());
            }
          }
        }
      }

      debugPrint(logger_,
                 utl::PAD,
                 "Router_ripup",
                 1,
                 "Ripping up {} routes",
                 ripup.size());

      standalone::emit({{"event","ripup"},{"iteration",iteration_count},{"removed",ripup.size()},{"failed",failed.size()}});
      // ripup routing
      for (auto& ripup_route : ripup) {
        uncommitRoute(ripup_route->getRouteEdges());
        ripup_route->resetRoute();
      }

      // update failed routes
      for (auto& route : failed) {
        // increment route priority
        route->increasePriority();
        route->resetRoute();
      }

      // push all back
      for (const auto& route : failed) {
        route_queue.push(route);
      }
      for (const auto& route : ripup) {
        route_queue.push(route);
      }

      if (gui_ != nullptr && logger_->debugCheck(utl::PAD, "Router", 2)) {
        gui_->pause(
            fmt::format("ripped up {} route(s) and requeued {} failed route(s) "
                        "in routing iteration {}",
                        ripup.size(),
                        failed.size(),
                        iteration_count),
            false);
      }
    }
  }

  reportFailedRoutes();
}

void RDLRouter::removeTerminalAccess(const TerminalAccess& access)
{
  for (const auto& [pt0, pt1] : access.added_edges) {
    boost::remove_edge(point_vertex_map_[pt0], point_vertex_map_[pt1], graph_);
  }

  for (const auto& pt : access.added_points) {
    removeGraphVertex(pt);
  }

  for (const auto& [pt0, pt1, weight] : access.removed_edges) {
    addGraphEdge(pt0, pt1, {.weight = weight});
  }
}

std::set<odb::Point> RDLRouter::generateTerminalAccessPoints(
    const odb::Point& pt,
    bool do_x) const
{
  std::set<odb::Point> pts;

  if (do_x) {
    for (const int x : x_grid_) {
      const odb::Point check(x, pt.y());
      if (!isEdgeObstructed(check, check, false)) {
        pts.insert(check);
      }
    }
  } else {
    for (const int y : y_grid_) {
      const odb::Point check(pt.x(), y);
      if (!isEdgeObstructed(check, check, false)) {
        pts.insert(check);
      }
    }
  }

  return pts;
}

template <class InputIt>
static odb::Point getValidGridPoint(
    InputIt begin,
    const InputIt& end,
    const std::function<bool(const odb::Point&)>& valid)
{
  odb::Point snap;
  while (begin != end) {
    if (valid(*begin)) {
      snap = *begin;
    } else {
      break;
    }
    begin++;
  }

  return snap;
}

void RDLRouter::cleanupGraphEdges(
    const std::unordered_map<odb::Point, GridGraphEdgeSet>& edges)
{
  if (edges.empty()) {
    return;
  }

  std::set<odb::Point> remove_pts;
  for (auto& [net, iterm_targets] : routing_targets_) {
    for (auto& [iterm, targets] : iterm_targets) {
      for (auto& target : targets) {
        remove_pts.insert(target.grid_access.begin(), target.grid_access.end());
      }
    }
  }

  for (const auto& pt : remove_pts) {
    auto find_pt = edges.find(pt);
    if (find_pt != edges.end()) {
      for (const auto& edge : find_pt->second) {
        boost::remove_edge(edge, graph_);
      }
    }
  }
}

void RDLRouter::populateTerminalAccessPoints(
    RouteTarget& target,
    std::unordered_map<odb::Point, GridGraphEdgeSet>& edges) const
{
  // Circle access: four axial exits, including the nearest track beyond clearance.
  const auto c=target.center;
  const double r=target.terminal->radius+width_/2.0+spacing_+2;
  auto axis=[&](const std::vector<int>& grid,bool x){
    auto hi=std::lower_bound(grid.begin(),grid.end(),(x?c.x():c.y())+r);
    for(int k=0;k<3 && hi!=grid.end();++k,++hi)
      target.grid_access.insert(x?odb::Point(*hi,c.y()):odb::Point(c.x(),*hi));
    auto lo=std::upper_bound(grid.begin(),grid.end(),(x?c.x():c.y())-r);
    for(int k=0;k<3 && lo!=grid.begin();++k){--lo;
      target.grid_access.insert(x?odb::Point(*lo,c.y()):odb::Point(c.x(),*lo));}
  };
  axis(x_grid_,true);axis(y_grid_,false);
}

void RDLRouter::cleanupTerminalAccessPoints(
    odb::dbITerm* iterm,
    std::vector<RouteTarget>& targets) const
{
  // map snapping points
  std::map<odb::Point, std::vector<RouteTarget*>> access_map;
  for (auto& target : targets) {
    for (const auto& snap : target.grid_access) {
      access_map[snap].push_back(&target);
    }
  }

  // check for overlapping points and remove from all but closest
  for (auto& [snap, target_ptrs] : access_map) {
    if (target_ptrs.size() < 2) {
      continue;
    }

    std::ranges::stable_sort(
        target_ptrs, [&snap](const RouteTarget* lhs, const RouteTarget* rhs) {
          return distance(snap, lhs->center) < distance(snap, rhs->center);
        });

    // keep closest, remove rest
    for (size_t i = 1; i < target_ptrs.size(); i++) {
      auto& access = target_ptrs[i]->grid_access;
      access.erase(snap);
    }
  }

  // remove empty targets
  for (auto target_itr = targets.begin(); target_itr != targets.end();) {
    if (target_itr->grid_access.empty()) {
      target_itr = targets.erase(target_itr);
    } else {
      target_itr++;
    }
  }
}

RDLRouter::TerminalAccess RDLRouter::insertTerminalAccess(
    const RouteTarget& target,
    const RouteTarget& source)
{
  TerminalAccess access;
  auto addpt=[&](odb::Point p){if(addGraphVertex(p))access.added_points.insert(p);};
  auto link=[&](odb::Point a,odb::Point b){
    if(a==b || isEdgeObstructed(a,b,false))return;
    if(boost::edge(point_vertex_map_.at(a),point_vertex_map_.at(b),graph_).second)return;
    if(addGraphEdge(a,b,{.check_obstructions=false}))access.added_edges.push_back({a,b});
  };
  addpt(target.center);
  for(auto snap:target.grid_access){
    if(isEdgeObstructed(target.center,snap,false))continue;
    addpt(snap);link(target.center,snap);
    bool horizontal=snap.y()==target.center.y();
    const auto& axis=horizontal?y_grid_:x_grid_;
    int value=horizontal?snap.y():snap.x();
    auto pos=std::lower_bound(axis.begin(),axis.end(),value);
    for(int k=-2;k<=2;++k){auto idx=int(pos-axis.begin())+k;
      if(idx<0 || idx>=int(axis.size()))continue;
      odb::Point p=horizontal?odb::Point(snap.x(),axis[idx]):odb::Point(axis[idx],snap.y());
      if(point_vertex_map_.contains(p))link(snap,p);
    }
  }
  return access;
}

void RDLRouter::uncommitRoute(const std::vector<RDLRouter::GridEdge>& route)
{ /* Filter is rebuilt from live routed segments before each search. */ }

odb::Rect RDLRouter::getPointObstruction(const odb::Point& pt) const
{
  const int check_dist = width_ / 2 + spacing_ + 1;
  return RDLSegment::getPointObstruction(pt, check_dist);
}

odb::Polygon RDLRouter::getEdgeObstruction(const odb::Point& pt0,
                                           const odb::Point& pt1) const
{
  const int check_dist = width_ / 2 + spacing_ + 1;
  return RDLSegment::getEdgeObstruction(pt0, pt1, check_dist);
}

bool RDLRouter::is45DegreeEdge(const odb::Point& pt0,
                               const odb::Point& pt1) const
{
  return RDLSegment::is45DegreeEdge(pt0, pt1);
}

GridGraphEdgeSet RDLRouter::getVertexEdges(const GridGraphVertex& vertex) const
{
  GridGraphEdgeSet edges;

  // The graph is undirected, so out_edges already yields every incident edge.
  GridGraph::out_edge_iterator oit, oend;
  std::tie(oit, oend) = boost::out_edges(vertex, graph_);
  for (; oit != oend; oit++) {
    edges.insert(*oit);
  }

  return edges;
}

std::vector<RDLRouter::GridEdge> RDLRouter::commitRoute(
    const std::vector<GridGraphVertex>& route)
{ return {}; /* Exact dynamic occupancy is applied by the filtered search graph. */ }

RDLRouter::GridEdge RDLRouter::removeGraphEdge(const GridGraphEdge& edge)
{
  const int64_t weight = graph_weight_[edge];
  boost::remove_edge(edge, graph_);

  return {vertex_point_map_[edge.m_source],
          vertex_point_map_[edge.m_target],
          weight};
}

std::vector<GridGraphVertex> RDLRouter::run(const odb::Point& source,
                                            const odb::Point& dest)
{
  wires_.clear();wire_tree_.clear();
  for(auto& n:routes_)for(auto& s:n->getSegments())if(s->isRouted() && n->getNet()!=active_net_){
    const auto& pts=s->getRoutePoints();
    for(size_t i=1;i<pts.size();++i){
      wire_tree_.insert({odb::Rect(pts[i-1],pts[i]),wires_.size()});
      wires_.push_back({pts[i-1],pts[i],n->getNet()});
    }
  }
  std::function<bool(GridGraphEdge)> legal=[this](GridGraphEdge e){return !isEdgeObstructed(vertex_point_map_.at(e.m_source),vertex_point_map_.at(e.m_target),true);};
  boost::filtered_graph<GridGraph,decltype(legal)> available(graph_,legal);
  standalone::search_expanded=0;
  const int num_vertices = boost::num_vertices(graph_);
  std::vector<GridGraphVertex> p(num_vertices);
  std::vector<int64_t> d(num_vertices);

  const GridGraphVertex& start = point_vertex_map_[source];
  const GridGraphVertex& goal = point_vertex_map_[dest];

  debugPrint(logger_,
             utl::PAD,
             "Router",
             1,
             "Route ({}, {}) -> ({}, {})",
             source.x(),
             source.y(),
             dest.x(),
             dest.y());

  try {
    // call astar named parameter interface
    boost::astar_search_tree(
        available,
        start,
        RDLRouterDistanceHeuristic(
            vertex_point_map_, p, start, dest, turn_penalty_),
        boost::predecessor_map(
            boost::make_iterator_property_map(
                p.begin(), boost::get(boost::vertex_index, graph_)))
            .distance_map(boost::make_iterator_property_map(
                d.begin(), boost::get(boost::vertex_index, graph_)))
            .visitor(RDLRouterGoalVisitor<GridGraphVertex>(goal)));
  } catch (const standalone::SearchLimit&) {
    standalone::emit({{"event","search_limit"}}); return {};
  } catch (const RDLRouterGoalFound&) {  // found a path to the goal
    std::list<GridGraphVertex> shortest_path;
    for (GridGraphVertex v = goal;; v = p[v]) {
      shortest_path.push_front(v);
      if (p[v] == v) {
        break;
      }
    }

    std::vector<GridGraphVertex> route(shortest_path.begin(),
                                       shortest_path.end());
    return route;
  }

  return {};
}

void RDLRouter::makeGraph()
{
  point_vertex_map_.clear();
  vertex_point_map_.clear();
  graph_.clear();

  graph_weight_ = boost::get(boost::edge_weight, graph_);

  odb::dbTrackGrid* tracks = block_->findTrackGrid(layer_);

  // filter grid points based on spacing requirements
  const int pitch = width_ + spacing_ - 1;
  const int start = std::numeric_limits<int>::min();
  x_grid_.clear();
  for (const auto& x : tracks->getGridX()) {
    bool add = false;
    if (x_grid_.empty()) {
      if (x >= start) {
        add = true;
      }
    } else {
      if (*x_grid_.rbegin() + pitch < x) {
        add = true;
      }
    }

    if (add) {
      x_grid_.push_back(x);
    }
  }
  y_grid_.clear();
  for (const auto& y : tracks->getGridY()) {
    bool add = false;
    if (y_grid_.empty()) {
      if (y >= start) {
        add = true;
      }
    } else {
      if (*y_grid_.rbegin() + pitch < y) {
        add = true;
      }
    }

    if (add) {
      y_grid_.push_back(y);
    }
  }

  for (const auto& x : x_grid_) {
    for (const auto& y : y_grid_) {
      addGraphVertex(odb::Point(x, y));
    }
  }

  debugPrint(logger_,
             utl::PAD,
             "Router",
             1,
             "Added {} vertices to graph",
             boost::num_vertices(graph_));

  for (size_t i = 0; i < x_grid_.size(); i++) {
    for (size_t j = 0; j < y_grid_.size(); j++) {
      const odb::Point center(x_grid_[i], y_grid_[j]);

      if (j + 1 < y_grid_.size()) {
        addGraphInitialEdge(center, {x_grid_[i], y_grid_[j + 1]});
      }
      if (j != 0) {
        addGraphInitialEdge(center, {x_grid_[i], y_grid_[j - 1]});
      }
      if (i != 0) {
        addGraphInitialEdge(center, {x_grid_[i - 1], y_grid_[j]});
      }
      if (i + 1 < x_grid_.size()) {
        addGraphInitialEdge(center, {x_grid_[i + 1], y_grid_[j]});
      }

      if (allow45_) {
        if (i % 2 == 1 || j % 2 == 1) {
          // only do every other position
          continue;
        }
        if (i + 1 < x_grid_.size() && j + 1 < y_grid_.size()) {
          addGraphInitialEdge(center, {x_grid_[i + 1], y_grid_[j + 1]});
        }
        if (i + 1 < x_grid_.size() && j != 0) {
          addGraphInitialEdge(center, {x_grid_[i + 1], y_grid_[j - 1]});
        }
        if (i != 0 && j + 1 < y_grid_.size()) {
          addGraphInitialEdge(center, {x_grid_[i - 1], y_grid_[j + 1]});
        }
        if (i != 0 && j != 0) {
          addGraphInitialEdge(center, {x_grid_[i - 1], y_grid_[j - 1]});
        }
      }
    }
  }

  // Create a deterministic ordering of map entries to ensure consistent R-tree
  // structure
  std::vector<std::pair<odb::Point, GridGraphVertex>> sorted_entries(
      point_vertex_map_.begin(), point_vertex_map_.end());
  std::ranges::sort(sorted_entries);

  std::vector<GridValue> grid_tree;
  grid_tree.reserve(sorted_entries.size());

  for (const auto& [point, vertex] : sorted_entries) {
    odb::Rect rect(point, point);
    for (const auto& edge : getVertexEdges(vertex)) {
      rect.merge(odb::Rect(vertex_point_map_[edge.m_source],
                           vertex_point_map_[edge.m_target]));
    }
    grid_tree.emplace_back(rect, vertex);
  }
  vertex_grid_tree_ = GridTree(grid_tree.begin(), grid_tree.end());

  debugPrint(logger_,
             utl::PAD,
             "Router",
             1,
             "Added {} edges to graph",
             boost::num_edges(graph_));
}

bool RDLRouter::isEdgeObstructed(const odb::Point& pt0,
                                 const odb::Point& pt1,
                                 bool use_routes) const
{
  for(const auto& keepout:standalone::keepouts)
    if(standalone::segment_rect_distance(pt0,pt1,keepout)<width_/2.0+spacing_+1)return true;
  for(const auto& fixed:standalone::fixed_wires){
    if(active_net_ && fixed.net==active_net_->name)continue;
    const double clearance=(width_+fixed.width)/2.0+spacing_+2;
    if(standalone::edge_distance(pt0,pt1,fixed.a,fixed.b)<clearance)return true;
  }
  odb::Rect box(pt0,pt1);odb::Rect query;box.bloat(width_+spacing_+2,query);
  for(auto it=obstructions_.qbegin(boost::geometry::index::intersects(query));it!=obstructions_.qend();++it){
    auto* t=static_cast<odb::dbITerm*>(std::get<3>(*it));
    if(active_net_ && t->net==active_net_)continue;
    if(standalone::point_distance(t->point,pt0,pt1)<t->radius+width_/2.0+spacing_+2)return true;
  }
  if(use_routes){
    for(auto it=wire_tree_.qbegin(boost::geometry::index::intersects(query));it!=wire_tree_.qend();++it){
      auto [a,b,net]=wires_[it->second];
      if(net!=active_net_ && standalone::edge_distance(pt0,pt1,a,b)<width_+spacing_+2)return true;
    }
  }
  return false;
}

bool RDLRouter::addGraphVertex(const odb::Point& point)
{
  if (point_vertex_map_.find(point) != point_vertex_map_.end()) {
    return false;
  }

  auto idx = boost::add_vertex(graph_);
  debugPrint(logger_,
             utl::PAD,
             "Router_vertex",
             1,
             "Adding point ({}, {}) as vertex {}",
             point.x(),
             point.y(),
             idx);
  point_vertex_map_[point] = idx;
  vertex_point_map_[idx] = point;

  return true;
}

void RDLRouter::removeGraphVertex(const odb::Point& point)
{
  auto find_idx = point_vertex_map_.find(point);
  if (find_idx == point_vertex_map_.end()) {
    return;
  }

  auto idx = find_idx->second;
  debugPrint(logger_,
             utl::PAD,
             "Router_vertex",
             1,
             "Removing point ({}, {}) as vertex {}",
             point.x(),
             point.y(),
             idx);
  point_vertex_map_.erase(point);
  vertex_point_map_.erase(idx);
}

bool RDLRouter::addGraphInitialEdge(const odb::Point& point0,
                                    const odb::Point& point1)
{
  return addGraphEdge(point0, point1, {.check_obstructions=false});
}

bool RDLRouter::addGraphEdge(const odb::Point& point0,
                             const odb::Point& point1,
                             const AddEdgeConfig& config)
{
  auto point0check = point_vertex_map_.find(point0);
  if (point0check == point_vertex_map_.end()) {
    debugPrint(logger_,
               utl::PAD,
               "Router_edge",
               1,
               "Failed to find vertex at ({}, {})",
               point0.x(),
               point0.y());
    return false;
  }
  auto point1check = point_vertex_map_.find(point1);
  if (point1check == point_vertex_map_.end()) {
    debugPrint(logger_,
               utl::PAD,
               "Router_edge",
               1,
               "Failed to find vertex at ({}, {})",
               point1.x(),
               point1.y());
    return false;
  }
  GridGraphVertex v0 = point0check->second;
  GridGraphVertex v1 = point1check->second;
  if (v0 == v1) {
    return false;
  }

  if (config.check_obstructions
      && isEdgeObstructed(point0, point1, config.check_routes)) {
    debugPrint(logger_,
               utl::PAD,
               "Router_edge",
               1,
               "Failed to add edge ({}, {}) -> ({}, {}) intersects obstruction",
               point0.x(),
               point0.y(),
               point1.x(),
               point1.y());
    return false;
  }

  bool added;
  GridGraphEdge edge;

  // For undirected graphs, we only need to check one direction
  // since edge (v0, v1) is the same as edge (v1, v0)
  bool exists;
  boost::tie(edge, exists) = boost::lookup_edge(v0, v1, graph_);
  if (exists) {
    return true;
  }

  boost::tie(edge, added) = boost::add_edge(v0, v1, graph_);
  if (!added) {
    return false;
  }

  int64_t weight = 0;
  if (config.weight.has_value()) {
    weight = config.weight.value();
  } else {
    const int64_t direction_bias = point0.y() == point1.y() ? 1 : 0;
    weight = distance(point0, point1) + direction_bias;
  }

  debugPrint(logger_,
             utl::PAD,
             "Router_edge",
             1,
             "Adding edge from ({}, {}) to ({}, {}) with weight {}",
             point0.x(),
             point0.y(),
             point1.x(),
             point1.y(),
             weight);
  graph_weight_[edge] = weight;

  return true;
}

std::vector<std::pair<odb::Point, odb::Point>> RDLRouter::simplifyRoute(
    const std::vector<odb::Point>& route) const
{
  std::vector<std::pair<odb::Point, odb::Point>> wire;

  enum class Direction
  {
    kUnset,
    kHorizontal,
    kVertical,
    kAngle45,
    kAngle135
  };

  auto get_direction
      = [](const odb::Point& s, const odb::Point& t) -> Direction {
    if (s.y() == t.y()) {
      return Direction::kHorizontal;
    }
    if (s.x() == t.x()) {
      return Direction::kVertical;
    }
    if (s.x() < t.x() && s.y() < t.y()) {
      return Direction::kAngle45;
    }
    if (s.x() > t.x() && s.y() > t.y()) {
      return Direction::kAngle45;
    }
    return Direction::kAngle135;
  };

  wire.emplace_back(route[0], route[1]);
  Direction direction
      = get_direction(wire.begin()->first, wire.begin()->second);
  for (size_t i = 2; i < route.size(); i++) {
    odb::Point s = wire.rbegin()->second;
    odb::Point t = route[i];

    Direction segment_direction = get_direction(s, t);
    if (direction == segment_direction) {
      // Extend segment
      wire.rbegin()->second = t;
    } else {
      // Determine if extentions are needed
      int extention = width_ / 2;
      if (direction == Direction::kHorizontal
          && segment_direction == Direction::kVertical) {
        const odb::Point& prev_s = wire.rbegin()->first;
        if (prev_s.x() < s.x()) {
          wire.rbegin()->second.setX(s.x() + extention);
        } else {
          wire.rbegin()->second.setX(s.x() - extention);
        }
        if (s.y() < t.y()) {
          s.setY(s.y() - extention);
        } else {
          s.setY(s.y() + extention);
        }
      } else if (direction == Direction::kVertical
                 && segment_direction == Direction::kHorizontal) {
        const odb::Point& prev_s = wire.rbegin()->first;
        if (prev_s.y() < s.y()) {
          wire.rbegin()->second.setY(s.y() + extention);
        } else {
          wire.rbegin()->second.setY(s.y() - extention);
        }
        if (s.x() < t.x()) {
          s.setX(s.x() - extention);
        } else {
          s.setX(s.x() + extention);
        }
      }

      // Start new segment
      wire.emplace_back(s, t);

      direction = segment_direction;
    }
  }

  return wire;
}

void RDLRouter::writeToDb(odb::dbNet* net,
                          const std::vector<odb::Point>& route,
                          const RouteTarget* source,
                          const RouteTarget* target,
                          const std::set<odb::Rect>& stubs)
{}

int RDLRouter::getBloatFactor() const
{
  return width_ / 2 + spacing_;
}

std::set<odb::Polygon> RDLRouter::getITermShapes(odb::dbITerm* iterm) const
{ return {}; }

void RDLRouter::populateObstructions(const std::vector<odb::dbNet*>& nets)
{
  obstructions_.clear();
  for(auto* t:block_->terms)obstructions_.insert({t->getBBox(),odb::Polygon(t->getBBox()),t->net,t});
}

int64_t RDLRouter::distance(const odb::Point& p0, const odb::Point& p1)
{
  const int64_t dx = p0.x() - p1.x();
  const int64_t dy = p0.y() - p1.y();
  return std::sqrt(dx * dx + dy * dy);
}

int64_t RDLRouter::distance(const TargetPair& pair)
{
  return distance(pair.target0->center, pair.target1->center);
}

bool RDLRouter::isCoverTerm(odb::dbITerm* term)
{ return true; }

odb::dbTechLayer* RDLRouter::getOtherLayer(odb::dbTechVia* via) const
{ return {}; }

odb::PtrMap<odb::dbITerm, std::vector<RouteTarget>>
RDLRouter::generateRoutingTargets(odb::dbNet* net) const
{
      odb::PtrMap<odb::dbITerm,std::vector<RouteTarget>> targets;
      for(auto* t:net->terms)targets[t].push_back({t->point,t->getBBox(),t,layer_,{}});
      return targets;
    }

bool RDLRouter::isDebugNet(odb::dbNet* net) const
{
  if (debug_net_ == nullptr) {
    return false;
  }

  return net == debug_net_;
}

bool RDLRouter::isDebugPin(odb::dbITerm* pin) const
{
  if (debug_pin_ == nullptr) {
    return false;
  }

  return pin == debug_pin_;
}

}  // namespace pad
