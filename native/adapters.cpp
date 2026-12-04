// REPLACE: void RDLRouter::populateTerminalAccessPoints(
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
// REPLACE: RDLRouter::TerminalAccess RDLRouter::insertTerminalAccess(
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
// REPLACE: bool RDLRouter::isEdgeObstructed(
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
// REPLACE: void RDLRouter::populateObstructions(
{
  obstructions_.clear();
  for(auto* t:block_->terms)obstructions_.insert({t->getBBox(),odb::Polygon(t->getBBox()),t->net,t});
}
// REPLACE: std::vector<RDLRouter::GridEdge> RDLRouter::commitRoute(
{ return {}; /* Exact dynamic occupancy is applied by the filtered search graph. */ }
// REPLACE: void RDLRouter::uncommitRoute(
{ /* Filter is rebuilt from live routed segments before each search. */ }
