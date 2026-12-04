// Standalone OpenROAD RDLRouter source adaptation. See README.md and upstream/LICENSE.
#include "generated/engine.cpp"

int main(int argc,char** argv){
  if(argc>1 && std::string(argv[1])=="--version"){
    std::cout<<"OpenROAD-RDLRouter-standalone 1.0 upstream 5df43f4989fe7c323a66b26c78e5f488f0c1e549\n";return 0;
  }
  try{
    json input;std::cin>>input;
    constexpr double scale=1000;
    auto integer=[](double v){if(!std::isfinite(v)||std::abs(v)>1000000)throw std::runtime_error("coordinate outside supported range");return int(std::llround(v*scale));};
    const auto& r=input.at("rules");
    standalone::keepouts.clear();
    standalone::fixed_wires.clear();
    for(const auto& k:r.value("keepouts",json::array())){
      const auto& v=k.at("rect");
      standalone::keepouts.emplace_back(integer(v[0]),integer(v[1]),integer(v[2]),integer(v[3]));
    }
    standalone::limit_seconds=input.value("time_limit",300.0);
    odb::dbBlock block;odb::dbTechLayer layer;
    double maxwidth=r.at("width");
    for(auto& pair:input.at("pairs"))maxwidth=std::max(maxwidth,pair.value("width",maxwidth));
    if(maxwidth<.001 || r.at("pitch").get<double>()<.001)
      throw std::runtime_error("width and pitch must be at least 0.001 input unit; use micrometre coordinates for finer geometry");
    layer.width=int(std::ceil(maxwidth*scale));layer.spacing=int(std::ceil(r.at("spacing").get<double>()*scale));
    auto bounds=r.at("boundary");int pitch=integer(r.at("pitch"));
    if(pitch<1)throw std::runtime_error("invalid grid pitch");
    const int inset=(layer.width+1)/2;
    for(int x=int(std::ceil(bounds[0].get<double>()*scale))+inset;x<=int(std::floor(bounds[2].get<double>()*scale))-inset;x+=pitch)block.tracks.xs.push_back(x);
    for(int y=int(std::ceil(bounds[1].get<double>()*scale))+inset;y<=int(std::floor(bounds[3].get<double>()*scale))-inset;y+=pitch)block.tracks.ys.push_back(y);
    std::map<std::string,std::unique_ptr<odb::dbNet>> netmap;
    std::vector<std::unique_ptr<odb::dbITerm>> terms;
    const auto options=input.value("routing_options",json::object());
    std::set<std::string> routable;
    const auto reroute=options.value("reroute_nets",json::array());
    if(!reroute.empty())for(const auto& name:reroute)routable.insert(name.get<std::string>());
    else for(auto& p:input.at("pairs"))routable.insert(p.at("net"));
    for(auto& t:input.at("terminals")){
      auto name=t.at("net").get<std::string>();
      if(!netmap.contains(name)){auto n=std::make_unique<odb::dbNet>();n->id=netmap.size();n->name=name;netmap[name]=std::move(n);}
      auto term=std::make_unique<odb::dbITerm>();term->id=terms.size();term->name=t.at("id").dump();term->net=netmap[name].get();
      term->point={integer(t.at("x")),integer(t.at("y"))};term->radius=t.at("diameter").get<double>()*scale/2;
      block.terms.push_back(term.get());term->net->terms.push_back(term.get());terms.push_back(std::move(term));
    }
    for(const auto& name:routable)if(!netmap.contains(name))throw std::runtime_error("routing_options references an unknown network");
    int order=0;
    for(const auto& name:options.value("net_order",json::array())){
      const auto value=name.get<std::string>();
      if(!netmap.contains(value))throw std::runtime_error("net_order references an unknown network");
      netmap.at(value)->route_order=order++;
    }
    for(const auto& route:options.value("fixed_routes",json::array())){
      const auto net=route.at("net").get<std::string>();
      if(!netmap.contains(net))throw std::runtime_error("fixed route references an unknown network");
      const int fixed_width=integer(route.at("width"));
      if(fixed_width<1)throw std::runtime_error("fixed route width must be positive");
      const auto& points=route.at("points");
      if(points.size()<2)throw std::runtime_error("fixed route requires at least two points");
      for(size_t i=1;i<points.size();++i){
        const auto& a=points[i-1];const auto& b=points[i];
        standalone::fixed_wires.push_back({{integer(a.at(0)),integer(a.at(1))},
                                           {integer(b.at(0)),integer(b.at(1))},net,fixed_width});
      }
    }
    std::vector<odb::dbNet*> nets;for(auto& [name,n]:netmap)if(routable.contains(name))nets.push_back(n.get());
    std::stable_sort(nets.begin(),nets.end(),[](const auto* a,const auto* b){
      if(a->route_order!=b->route_order)return a->route_order<b->route_order;
      return a->name<b->name;
    });
    utl::Logger logger;odb::PtrMap<odb::dbITerm,odb::dbITerm*> routingmap;
    pad::RDLRouter router(&logger,&block,&layer,nullptr,nullptr,routingmap,layer.width,layer.spacing,r.value("diagonal",true),false,r.value("bend_penalty",0.0),40);
    json best=json::array();size_t bestcount=0;
    standalone::snapshot=[&]{
      json now=json::array();
      for(auto& n:router.getRoutes())for(auto& s:n->getSegments())if(s->isRouted()){
        json points=json::array();for(auto p:s->getRoutePoints())points.push_back({p.x()/scale,p.y()/scale});
        now.push_back({{"source",s->getRouteTargetSource()->terminal->id},{"target",s->getRouteTargetDestination()->terminal->id},{"net",n->getNet()->name},{"points",points}});
      }
      if(now.size()>bestcount){bestcount=now.size();best=std::move(now);standalone::emit({{"event","best"},{"routed",bestcount}});}
    };
    bool timeout=false;
    standalone::emit({{"event","engine"},{"upstream","5df43f4989fe7c323a66b26c78e5f488f0c1e549"},{"width",maxwidth},{"pitch",r.at("pitch")}});
    if(!nets.empty())try{router.route(nets);}catch(const standalone::Timeout&){timeout=true;}
    standalone::snapshot();
    standalone::emit({{"event","result"},{"routes",best},{"timed_out",timeout},{"expanded",standalone::expanded},{"effective_width",maxwidth}});
    return 0;
  }catch(const std::exception& e){std::cerr<<e.what()<<std::endl;return 1;}
}
