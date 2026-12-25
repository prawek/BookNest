// CPU-only TorchScript runner. One process owns exactly one voice.
#include <torch/script.h>
#include <torch/csrc/jit/runtime/graph_executor.h>
#include <ATen/Parallel.h>
#include <iostream>
#include <sstream>
#include <vector>
#include <algorithm>
int main(int argc, char **argv) {
  if(argc!=2) return 2;
  try {
    at::set_num_threads(1);
    at::set_num_interop_threads(1);
    at::NoGradGuard guard;
    torch::jit::getExecutorMode() = false;
    torch::jit::setGraphExecutorOptimize(false);
    at::globalContext().setUserEnabledMkldnn(false);
    auto model = torch::jit::load(argv[1],c10::Device(c10::kCPU));
    model.eval();
    std::optional<torch::jit::Module> accent;
    std::string line;
    while(std::getline(std::cin,line)){
      if (line.rfind("ACC ",0)==0) {
        if (!accent) accent=torch::jit::load(std::string(argv[1])+".acc");
        std::istringstream input(line.substr(4));
        std::vector<std::string> words;
        for(std::string word;input>>word;) words.push_back(word);
        auto result=accent->forward({words}).toTuple();
        for(int j=0;j<2;j++){
          auto probs=result->elements()[j].toTensor().softmax(1);
          auto best=probs.max(1);
          auto ids=std::get<1>(best);
          for(int i=0;i<words.size();i++)
            std::cout << (std::get<0>(best)[i].item<float>()>0.5 ? ids[i].item<int64_t>():-1) << ' ';
        }
        std::cout << std::endl;
        continue;
      }
      at::Tensor signal;
      int64_t length;
      {
        bool ru=line.rfind("RU ",0)==0;
        auto sep=line.find('|');
        if(sep==std::string::npos || line.size()>2048) return 3;
        auto sp=at::tensor({int64_t(std::stoll(line.substr(3,sep-3)))},at::kLong);
        auto mid=line.find('|',sep+1);
        if(ru){
          std::istringstream input(line.substr(mid+1));
          std::vector<int64_t> ids,types;
          int64_t id,t;
          while(input>>id>>t){ ids.push_back(id);types.push_back(t); }
          auto seq=at::tensor(ids,at::kLong).unsqueeze(0);
          auto kind=at::tensor(types,at::kLong).unsqueeze(0);
          auto rates=at::ones_like(seq,at::kFloat);
          c10::Dict<int64_t,int64_t> durs;
          signal=model.forward({seq,sp,24000,durs,rates,rates,c10::IValue(),c10::IValue(),"cpu",-1,false,kind,at::zeros_like(seq)}).toTuple()->elements()[0].toTensor().flatten();
          length=signal.numel();
        } else {
        c10::List<std::optional<int64_t>> breaks;
        breaks.push_back(std::nullopt);
        std::vector<torch::jit::IValue> args={std::vector<std::string>{line.substr(sep+1,mid-sep-1)},
                    std::vector<std::string>{line.substr(mid+1)},breaks,
                    std::vector<double>{1.},std::vector<double>{1.},sp,24000,"cpu"};

        auto pair=model.forward(args).toTuple();
        signal=pair->elements()[0].toTensor().flatten();
        length=signal.numel();
        }
      }
      auto pcm = signal.narrow(0,0,std::min<int64_t>(length,signal.numel())).clamp(-1,1).mul(32767).to(at::kShort).contiguous();
      uint32_t size = pcm.numel()*2;
      std::cout.write(reinterpret_cast<const char*>(&size),4);
      std::cout.write(reinterpret_cast<const char*>(pcm.data_ptr<int16_t>()),size).flush();
    }
  } catch(const std::exception& e) {std::cerr << e.what() << std::endl; return 5;}
}
