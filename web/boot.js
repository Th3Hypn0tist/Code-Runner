import { createHttpDwhAdapter, loadSiteTree, composeWebPage } from "/lib/webengine/webengine.js";
const token=document.querySelector('meta[name="expose-token"]').content;
const fetchLocal=(url,options={})=>fetch(url,{...options,headers:{...(options.headers||{}),"X-Expose-Token":token}});
const dwh=createHttpDwhAdapter({endpoint:"/api/project",fetchImpl:fetchLocal});
const execute=async(action,{context})=>{
  const response=await fetchLocal("/api/action",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action,parameters:context})});
  const data=await response.json();
  if(!response.ok) throw Error(data.error||"Action failed");
  return data.result;
};
try{
  const siteTree=await loadSiteTree({dwh});
  const result=await composeWebPage({dwh,siteTree,currentPath:"/",rendererContext:{dwh,execute}});
  document.querySelector("#mount").replaceChildren(result.composition.root);
  for(const placement of result.placements) if(placement.result.error) throw placement.result.error;
}catch(error){document.querySelector("#mount").textContent=String(error);}
